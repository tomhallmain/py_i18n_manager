"""Tests for utils/llm_config.py: the "llm" config section, settings and clients."""

import threading

import pytest

from lib.llm import GenerationResult, LLMUnavailable, usage
from lib.llm.client import reset_shared_state
from lib.llm.settings import BACKEND_OLLAMA, BACKEND_OPENAI_COMPATIBLE, DEFAULT_BASE_URLS
from test_utils import isolated_settings_and_cache_env
import utils.llm_config as llm_config
from utils.llm_config import (
    DEFAULT_SERVER_CONFIG,
    STATE_CATALOG_REVIEW,
    STATE_TRANSLATION,
    ConfiguredLLM,
    clear_llm_clients,
    get_llm_client,
    llm_server_config,
    llm_settings,
    save_llm_server_config,
    source_excerpts_allowed,
)
from utils.globals import SourceExcerptMode


@pytest.fixture(autouse=True)
def _isolated_llm_config():
    with isolated_settings_and_cache_env(prefix=".tmp_llm_config_"):
        clear_llm_clients()
        usage.reset_usage()
        yield
        clear_llm_clients()
        usage.reset_usage()
        reset_shared_state()


def test_bundled_defaults_match_module_defaults():
    assert llm_server_config() == DEFAULT_SERVER_CONFIG


def test_default_settings_point_at_basalt():
    s = llm_settings(STATE_TRANSLATION)
    assert s.backend == BACKEND_OPENAI_COMPATIBLE
    assert s.resolved_base_url == DEFAULT_BASE_URLS[BACKEND_OPENAI_COMPATIBLE].rstrip("/")
    assert s.state_key == STATE_TRANSLATION
    assert s.history_dir


def test_saved_values_are_used_and_others_kept():
    assert save_llm_server_config(backend=BACKEND_OLLAMA, base_url=" http://box:11434 ")
    assert save_llm_server_config(api_key="secret")
    c = llm_server_config()
    assert (c["backend"], c["api_key"]) == (BACKEND_OLLAMA, "secret")
    s = llm_settings(STATE_TRANSLATION)
    assert s.backend == BACKEND_OLLAMA
    assert s.resolved_base_url == "http://box:11434"
    assert s.timeout_seconds == float(DEFAULT_SERVER_CONFIG["timeout_seconds"])


@pytest.mark.parametrize(
    "mode, base_url, model, expected",
    [
        (SourceExcerptMode.LOCAL_ONLY, "", "qwen", True),
        (SourceExcerptMode.LOCAL_ONLY, "http://box:11434", "qwen", False),
        (SourceExcerptMode.LOCAL_ONLY, "", "gpt-oss:120b-cloud", False),
        (SourceExcerptMode.ALWAYS, "https://api.example.com/v1", "qwen", True),
        (SourceExcerptMode.NEVER, "", "qwen", False),
    ],
)
def test_source_excerpts_follow_mode_and_server(mode, base_url, model, expected):
    assert save_llm_server_config(base_url=base_url)
    assert source_excerpts_allowed(mode, model) is expected


def test_no_source_excerpts_with_invalid_server_config():
    assert save_llm_server_config(backend="unknown")
    assert not source_excerpts_allowed(SourceExcerptMode.LOCAL_ONLY, "qwen")


def test_unknown_config_key_is_a_programming_error():
    with pytest.raises(ValueError):
        save_llm_server_config(model="x")


def test_invalid_configuration_is_unavailable():
    save_llm_server_config(backend="nope")
    with pytest.raises(LLMUnavailable):
        llm_settings(STATE_TRANSLATION)
    save_llm_server_config(backend=BACKEND_OPENAI_COMPATIBLE, thinking_model="maybe")
    with pytest.raises(LLMUnavailable):
        llm_settings(STATE_TRANSLATION)


def test_client_is_reused_until_settings_change():
    first = get_llm_client(STATE_TRANSLATION)
    assert get_llm_client(STATE_TRANSLATION) is first
    assert get_llm_client(STATE_CATALOG_REVIEW) is not first
    save_llm_server_config(timeout_seconds=60)
    assert get_llm_client(STATE_TRANSLATION) is not first


class _FakeClient:
    def __init__(self, text="answer", block=None):
        self.text = text
        self.block = block
        self.requests = []
        self.started = threading.Event()

    def generate(self, req, cancel=None, priority=None):
        self.requests.append(req)
        self.started.set()
        if self.block is not None:
            assert cancel.wait(5)
            cancel.raise_if_cancelled()
        return GenerationResult(text=self.text)


def test_configured_llm_sends_model_and_prompts(monkeypatch):
    fake = _FakeClient()
    monkeypatch.setattr(llm_config, "get_llm_client", lambda state_key: fake)
    llm = ConfiguredLLM("models/Some-Model.basalt", STATE_TRANSLATION)
    assert llm.generate_text("hello", system_prompt="be brief", timeout=12) == "answer"
    req = fake.requests[0]
    assert req.model == "models/Some-Model.basalt"
    assert req.timeout == 12
    assert [(m.role, m.text) for m in req.messages] == [("system", "be brief"), ("user", "hello")]


def test_configured_llm_without_system_prompt_sends_only_the_prompt(monkeypatch):
    fake = _FakeClient()
    monkeypatch.setattr(llm_config, "get_llm_client", lambda state_key: fake)
    ConfiguredLLM("m", STATE_TRANSLATION).generate_text("hello")
    assert [m.role for m in fake.requests[0].messages] == ["user"]


def test_cancel_generation_stops_a_running_request(monkeypatch):
    from lib.llm import LLMGenerationCancelled

    fake = _FakeClient(block=True)
    monkeypatch.setattr(llm_config, "get_llm_client", lambda state_key: fake)
    llm = ConfiguredLLM("m", STATE_TRANSLATION)
    errors = []

    def run():
        try:
            llm.generate_text("hello")
        except LLMGenerationCancelled as e:
            errors.append(e)

    thread = threading.Thread(target=run)
    thread.start()
    assert fake.started.wait(5)
    llm.cancel_generation()
    thread.join(5)
    assert not thread.is_alive()
    assert len(errors) == 1

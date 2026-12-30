"""Builds LLM settings and clients from the app's configuration.

lib.llm takes its settings as an argument; this module is the one place that
reads the "llm" config section (server, backend, API key, behaviour) for it.
The server settings are global; models are chosen per use through
SettingsManager (per translation mode, with project overrides) and sent with
each request.
"""

from __future__ import annotations

import threading
from typing import Dict, List, Optional, Set, Tuple

from lib.llm import (
    PRIORITY_BACKGROUND,
    CancelToken,
    GenerationRequest,
    LLMClient,
    LLMSettings,
    LLMUnavailable,
    Message,
    reset_shared_state,
)
from lib.llm.settings import DEFAULT_BASE_URLS
from utils.app_paths import user_data_path
from utils.globals import SourceExcerptMode
from utils.logging_setup import get_logger
from utils.translations import _

logger = get_logger("llm_config")

CONFIG_SECTION = "llm"

# Values used for keys missing from the "llm" config section. Kept in step
# with configs/default_config.json.
DEFAULT_SERVER_CONFIG = {
    "backend": "openai_compatible",
    # Empty: lib.llm.settings.DEFAULT_BASE_URLS for the backend.
    "base_url": "",
    "api_key": "",
    "timeout_seconds": 180,
    # "auto", true or false.
    "thinking_model": "auto",
    # Match the server's own limit (Basalt: --max-running, default 1).
    "max_concurrent_requests": 1,
    "use_streaming": False,
    "stream_redundancy": False,
    "thinking_budget_chars": None,
    "track_prompts_and_responses": False,
    # Ollama only: context size in tokens (null: the model's default) and how
    # long the model stays loaded ("": the server's default).
    "context_length": None,
    "keep_alive": "",
    # Requests per day to a server on another machine; 0: no limit.
    "daily_request_limit": 0,
}

# Failure counting and prompt history are kept apart per use.
STATE_TRANSLATION = "translation"
STATE_TRANSLATION_MULTI_LOCALE = "translation_multi_locale"
STATE_CATALOG_REVIEW = "catalog_review"
STATE_CHAT = "chat"

_clients_lock = threading.Lock()
_clients: Dict[str, Tuple[LLMSettings, LLMClient]] = {}


def llm_server_config() -> dict:
    """The "llm" config section, with defaults for missing keys."""
    # Resolved per call so a swapped-in config_manager (tests) is used.
    from utils.config import config_manager

    values = dict(DEFAULT_SERVER_CONFIG)
    stored = config_manager.get(CONFIG_SECTION)
    if isinstance(stored, dict):
        values.update(stored)
    return values


def save_llm_server_config(**values) -> bool:
    """Save the given keys of the "llm" config section, keeping the others."""
    unknown = set(values) - set(DEFAULT_SERVER_CONFIG)
    if unknown:
        raise ValueError(f"Unknown LLM config keys: {', '.join(sorted(unknown))}")
    from utils.config import config_manager

    section = config_manager.get(CONFIG_SECTION)
    section = dict(section) if isinstance(section, dict) else {}
    section.update(values)
    return config_manager.set(CONFIG_SECTION, section)


def default_base_url(backend: str) -> str:
    return DEFAULT_BASE_URLS.get(backend, "")


def llm_settings(state_key: str) -> LLMSettings:
    """Server settings for one use. Raises LLMUnavailable for invalid values."""
    c = llm_server_config()
    try:
        return LLMSettings(
            backend=c["backend"],
            base_url=(c["base_url"] or "").strip() or None,
            api_key=c["api_key"] or "",
            timeout_seconds=c["timeout_seconds"],
            thinking_model=c["thinking_model"],
            max_concurrent_requests=c["max_concurrent_requests"],
            use_streaming=c["use_streaming"],
            stream_redundancy=c["stream_redundancy"],
            thinking_budget_chars=c["thinking_budget_chars"],
            track_prompts_and_responses=c["track_prompts_and_responses"],
            history_dir=user_data_path(),
            state_key=state_key,
            context_length=c["context_length"],
            keep_alive=c["keep_alive"],
            daily_request_limit=c["daily_request_limit"],
        )
    except (TypeError, ValueError) as e:
        raise LLMUnavailable(_("The LLM configuration is invalid: {0}").format(e)) from e


def source_excerpts_allowed(mode: SourceExcerptMode, model_name: str) -> bool:
    """Whether source code may go to the configured server with ``model_name``.

    Ollama serves cloud models through the local server; their names end in ``cloud``.
    """
    if mode == SourceExcerptMode.LOCAL_ONLY:
        if model_name.lower().endswith("cloud"):
            return False
        try:
            return not llm_settings(STATE_TRANSLATION).is_remote
        except LLMUnavailable:
            return False
    return mode == SourceExcerptMode.ALWAYS


def get_llm_client(state_key: str) -> LLMClient:
    """The shared client for *state_key*, rebuilt when the server settings change."""
    settings = llm_settings(state_key)
    with _clients_lock:
        cached = _clients.get(state_key)
        if cached is not None and cached[0] == settings:
            return cached[1]
        if cached is not None:
            # Failure counts and health belong to the old server.
            reset_shared_state()
        client = LLMClient(settings)
        _clients[state_key] = (settings, client)
        return client


def clear_llm_clients() -> None:
    with _clients_lock:
        _clients.clear()
    reset_shared_state()


class ConfiguredLLM:
    """One model on the configured server, for one use (*state_key*).

    generate_text() and generate_reply() block, so callers run them off the UI thread;
    cancel_generation() stops the generations running at the time from any
    thread.
    """

    def __init__(self, model_name: str, state_key: str) -> None:
        self.model_name = model_name
        self.state_key = state_key
        self._tokens: Set[CancelToken] = set()
        self._lock = threading.Lock()

    def generate_text(
        self,
        prompt: str,
        *,
        system_prompt: Optional[str] = None,
        timeout: Optional[float] = None,
        priority: int = PRIORITY_BACKGROUND,
    ) -> str:
        """The answer to *prompt* with any reasoning removed. *timeout* None
        uses the configured timeout.

        Raises LLMResponseException (LLMBatchStoppingException for failures
        a batch should stop on) and LLMGenerationCancelled."""
        messages = [Message.system(system_prompt)] if system_prompt else []
        messages.append(Message.user(prompt))
        return self.generate_reply(messages, timeout=timeout, priority=priority)

    def generate_reply(
        self,
        messages: List[Message],
        *,
        timeout: Optional[float] = None,
        priority: int = PRIORITY_BACKGROUND,
    ) -> str:
        """The next answer in a conversation; otherwise like generate_text()."""
        req = GenerationRequest(messages, model=self.model_name, timeout=timeout)
        token = CancelToken()
        with self._lock:
            self._tokens.add(token)
        try:
            result = get_llm_client(self.state_key).generate(req, cancel=token, priority=priority)
        finally:
            with self._lock:
                self._tokens.discard(token)
        return result.text

    def cancel_generation(self) -> None:
        with self._lock:
            tokens = list(self._tokens)
        for token in tokens:
            token.cancel()

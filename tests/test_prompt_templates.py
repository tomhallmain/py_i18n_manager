"""Tests for the default prompt templates and how stored copies of them are treated."""

import json
from pathlib import Path

import pytest

from test_utils import isolated_settings_and_cache_env
from i18n.prompt_templates import MULTI_LOCALE_TEMPLATE, SINGLE_LOCALE_TEMPLATE
from utils.settings_manager import SettingsManager

FORMER_DEFAULT = SINGLE_LOCALE_TEMPLATE.former_defaults[0]
CUSTOM = "CUSTOM {source_text} {target_locale} {context}"
PROJECT = "C:/tmp/llm-prompts-test-project"


@pytest.fixture
def settings():
    with isolated_settings_and_cache_env(prefix=".tmp_prompt_templates_"):
        yield SettingsManager()


def _stored_globally(key="llm_prompt_template"):
    from utils.config import config_manager

    if not config_manager.user_config_path.exists():
        return None
    saved = json.loads(config_manager.user_config_path.read_text(encoding="utf-8"))
    return saved.get("translation", {}).get(key)


def test_bundled_config_has_no_template():
    path = Path(__file__).parent.parent / "configs" / "default_config.json"
    assert "llm_prompt_template" not in json.loads(path.read_text(encoding="utf-8"))["translation"]


@pytest.mark.parametrize("kind", [SINGLE_LOCALE_TEMPLATE, MULTI_LOCALE_TEMPLATE])
def test_defaults_can_be_filled_in(kind):
    text = kind.default.format(
        source_locale="en", target_locale="es", target_locales="es, fr", source_text="Hello", context="CTX"
    )
    assert "Hello" in text and "CTX" in text and "{0}" in text


@pytest.mark.parametrize("kind", [SINGLE_LOCALE_TEMPLATE, MULTI_LOCALE_TEMPLATE])
def test_every_former_default_stands_for_the_current_one(kind):
    assert kind.former_defaults
    for former in kind.former_defaults:
        assert "translate them appropriately" in former
        assert kind.resolve(former) == kind.default
    assert "translate them appropriately" not in kind.default


def test_former_default_with_other_whitespace_is_recognized():
    changed = FORMER_DEFAULT.replace("\n", "  \r\n") + "\r\n\r\n"
    assert SINGLE_LOCALE_TEMPLATE.resolve(changed) == SINGLE_LOCALE_TEMPLATE.default
    edited = FORMER_DEFAULT + "\nUse formal address."
    assert SINGLE_LOCALE_TEMPLATE.resolve(edited) == edited


@pytest.mark.parametrize("stored", [None, "", "  \n", 5])
def test_unusable_stored_value(stored):
    assert SINGLE_LOCALE_TEMPLATE.resolve(stored) is None


def test_stored_former_default_gives_the_current_default(settings):
    from utils.config import config_manager

    assert settings.get_llm_prompt_template() == SINGLE_LOCALE_TEMPLATE.default
    assert config_manager.set("translation.llm_prompt_template", FORMER_DEFAULT)
    assert settings.get_llm_prompt_template() == SINGLE_LOCALE_TEMPLATE.default
    assert settings.save_project_setting(PROJECT, "llm_prompt_template", FORMER_DEFAULT)
    assert settings.get_llm_prompt_template(PROJECT) == SINGLE_LOCALE_TEMPLATE.default


def test_saving_the_default_removes_the_stored_template(settings):
    assert settings.save_llm_prompt_template(CUSTOM)
    assert _stored_globally() == CUSTOM
    assert settings.save_llm_prompt_template(SINGLE_LOCALE_TEMPLATE.default)
    assert _stored_globally() is None
    assert settings.get_llm_prompt_template() == SINGLE_LOCALE_TEMPLATE.default


def test_project_stores_only_what_differs_from_the_global_template(settings):
    assert settings.save_llm_prompt_template(CUSTOM, PROJECT)
    assert settings.has_project_llm_prompt_template(PROJECT)
    assert settings.save_llm_prompt_template(SINGLE_LOCALE_TEMPLATE.default, PROJECT)
    assert not settings.has_project_llm_prompt_template(PROJECT)


def test_project_can_use_the_default_while_the_global_template_is_custom(settings):
    assert settings.save_llm_prompt_template(CUSTOM)
    assert settings.save_llm_prompt_template(SINGLE_LOCALE_TEMPLATE.default, PROJECT)
    assert settings.get_llm_prompt_template(PROJECT) == SINGLE_LOCALE_TEMPLATE.default
    assert settings.get_llm_prompt_template() == CUSTOM


def test_removing_a_config_value_that_is_not_there(settings):
    from utils.config import config_manager

    assert config_manager.remove("translation.unknown")
    assert config_manager.remove("unknown.section.key")

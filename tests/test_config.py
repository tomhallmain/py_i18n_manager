"""Tests for what ConfigManager stores in user_config.json and how stored values are read."""

import json

import pytest

from test_utils import isolated_settings_and_cache_env
from utils.config import FORMER_DEFAULTS, ConfigManager
from utils.settings_manager import SettingsManager

MAX_ITEMS = "ui.recent_projects.max_items"


@pytest.fixture
def config():
    """The isolated config_manager singleton."""
    with isolated_settings_and_cache_env(prefix=".tmp_config_"):
        import utils.config as config_module

        yield config_module.config_manager


def _stored(config):
    return json.loads(config.user_config_path.read_text(encoding="utf-8"))


def _store(config, values):
    config.user_config_path.write_text(json.dumps(values), encoding="utf-8")
    config.config = config.load_config()


def test_set_stores_only_the_given_value(config):
    assert config.set("translation.llm_model", "some-model")
    assert _stored(config) == {"translation": {"llm_model": "some-model"}}
    assert config.get("translation.default_locale") == "en"


def test_set_keeps_other_stored_values(config):
    assert config.set("translation.llm_model", "some-model")
    assert config.set("translation.llm_catalog_survey", True)
    assert _stored(config) == {"translation": {"llm_model": "some-model", "llm_catalog_survey": True}}


def test_remove_brings_back_the_default(config):
    default = config.get("translation.llm_model")
    assert config.set("translation.llm_model", "some-model")
    assert config.remove("translation.llm_model")
    assert config.get("translation.llm_model") == default


def test_current_defaults_are_not_former_ones(config):
    for key, former_values in FORMER_DEFAULTS.items():
        assert ConfigManager().get(key) not in former_values


@pytest.mark.parametrize("former", FORMER_DEFAULTS[MAX_ITEMS])
def test_stored_former_max_items_gives_the_current_default(config, former):
    _store(config, {"ui": {"recent_projects": {"max_items": former}}})
    assert SettingsManager().max_recent_projects() == SettingsManager.DEFAULT_MAX_RECENT_PROJECTS
    assert config.set("translation.llm_model", "some-model")
    assert "max_items" not in _stored(config)["ui"]["recent_projects"]


def test_chosen_max_items_is_kept(config):
    _store(config, {"ui": {"recent_projects": {"max_items": 50}}})
    assert SettingsManager().max_recent_projects() == 50


def test_recent_projects_are_filled_up_past_the_former_cap(config, tmp_path):
    projects = []
    for i in range(20):
        path = tmp_path / f"project_{i}"
        path.mkdir()
        projects.append(str(path))
    _store(config, {"ui": {"recent_projects": {"max_items": 10}}})
    manager = SettingsManager()
    manager.settings_file.write_text(json.dumps({
        "recent_projects": projects[:10],
        "project_settings": {path: {} for path in projects},
    }), encoding="utf-8")
    assert sorted(manager.load_recent_projects()) == sorted(projects)

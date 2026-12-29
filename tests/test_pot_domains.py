"""Tests for POT files with other names than base.pot and for projects with several of them."""

import os

import pytest

from helpers import FakeSettingsManager
from i18n.bulk_pot_analyzer import BulkPotAnalyzer
from i18n.i18n_manager import I18NManager
from i18n.python.python_i18n_manager import POT_DOMAIN_SETTING, PythonI18NManager
from i18n.translation_group import TranslationKey
from i18n.translation_manager_results import TranslationAction
from utils.globals import ProjectType

_HEADER = 'msgid ""\nmsgstr "Content-Type: text/plain; charset=UTF-8\\n"\n\n'


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _project(root, locale_dir="locale", **domains):
    """A project with a catalog per domain ({domain: {msgid: French text}})."""
    for domain, entries in domains.items():
        pot = "".join(f'msgid "{msgid}"\nmsgstr ""\n\n' for msgid in entries)
        po = "".join(f'msgid "{msgid}"\nmsgstr "{text}"\n\n' for msgid, text in entries.items())
        _write(root / locale_dir / f"{domain}.pot", _HEADER + pot)
        _write(root / locale_dir / "fr" / "LC_MESSAGES" / f"{domain}.po", _HEADER + po)
    return root


def _msgids(manager):
    return {key.msgid for key in manager.translations}


@pytest.fixture
def two_domains(tmp_path):
    return _project(tmp_path, base={"Hello": "Bonjour"}, admin={"Users": "Utilisateurs", "Roles": ""})


@pytest.mark.parametrize("locale_dir", ["locale", "locales"])
def test_single_pot_file_with_another_name(tmp_path, locale_dir):
    _project(tmp_path, locale_dir, messages={"Hello": "Bonjour"})
    manager = PythonI18NManager(str(tmp_path))
    results = manager.manage_translations()
    assert results.action_successful
    assert not results.needs_setup()
    assert _msgids(manager) == {"Hello"}

    manager.translations[TranslationKey("Hello")].add_translation("fr", "Salut")
    assert manager.manage_translations(TranslationAction.WRITE_PO_FILES, {"fr"}).action_successful
    assert manager.manage_translations(TranslationAction.WRITE_MO_FILES).action_successful
    folder = tmp_path / locale_dir / "fr" / "LC_MESSAGES"
    assert "Salut" in (folder / "messages.po").read_text(encoding="utf-8")
    assert sorted(os.listdir(folder)) == ["messages.mo", "messages.po"]


def test_single_pot_file_with_another_name_is_generated_in_place(tmp_path):
    _project(tmp_path, messages={"Hello": "Bonjour"})
    _write(tmp_path / "app.py", '_("New")\n')
    assert PythonI18NManager(str(tmp_path)).generate_pot_file()
    assert "New" in (tmp_path / "locale" / "messages.pot").read_text(encoding="utf-8")
    assert not (tmp_path / "locale" / "base.pot").exists()


def test_po_files_name_a_missing_pot_file(tmp_path):
    _project(tmp_path, messages={"Hello": "Bonjour"})
    (tmp_path / "locale" / "messages.pot").unlink()
    assert PythonI18NManager(str(tmp_path)).get_pot_file_path().endswith("messages.pot")


def test_base_is_managed_unless_another_is_chosen(two_domains):
    manager = PythonI18NManager(str(two_domains))
    assert manager.list_pot_domains() == ["admin", "base"]
    assert manager.manage_translations().action_successful
    assert _msgids(manager) == {"Hello"}


def test_saved_choice_is_used(two_domains):
    settings = FakeSettingsManager()
    settings.save_project_setting(str(two_domains), POT_DOMAIN_SETTING, "admin")
    assert PythonI18NManager(str(two_domains), settings_manager=settings).get_pot_domain() == "admin"
    settings.save_project_setting(str(two_domains), POT_DOMAIN_SETTING, "gone")
    assert PythonI18NManager(str(two_domains), settings_manager=settings).get_pot_domain() == "base"


def test_switching_replaces_the_catalog_and_writes_only_its_files(two_domains):
    manager = I18NManager(str(two_domains), project_type=ProjectType.PYTHON)
    manager.manage_translations()
    folder = two_domains / "locale" / "fr" / "LC_MESSAGES"
    base_before = (folder / "base.po").read_bytes()

    manager.set_pot_domain("admin")
    assert not manager.translations
    manager.manage_translations()
    assert _msgids(manager) == {"Users", "Roles"}
    manager.translations[TranslationKey("Roles")].add_translation("fr", "Rôles")
    assert manager.manage_translations(TranslationAction.WRITE_PO_FILES, {"fr"}).action_successful
    assert "Rôles" in (folder / "admin.po").read_text(encoding="utf-8")
    assert (folder / "base.po").read_bytes() == base_before


def test_unknown_pot_file_cannot_be_chosen(two_domains):
    with pytest.raises(ValueError):
        PythonI18NManager(str(two_domains)).set_pot_domain("other")


def test_added_pot_file_does_not_change_where_a_loaded_catalog_is_written(tmp_path):
    _project(tmp_path, messages={"Hello": "Bonjour"})
    manager = PythonI18NManager(str(tmp_path))
    manager.manage_translations()
    _project(tmp_path, base={"Other": "Autre"})
    assert manager.get_po_file_path("fr").endswith("messages.po")
    manager.manage_translations()
    assert _msgids(manager) == {"Hello"}


def test_generation_needs_a_configuration_per_pot_file(two_domains):
    _write(two_domains / "app.py", '_("Main text")\n')
    _write(two_domains / "admin" / "views.py", '_("Admin text")\n')
    manager = PythonI18NManager(str(two_domains))
    pot = two_domains / "locale" / "base.pot"
    before = pot.read_bytes()
    assert not manager.generate_pot_file()
    assert "babel-base.cfg" in manager._last_generate_base_error
    assert pot.read_bytes() == before

    _write(two_domains / "babel-base.cfg", "[ignore: admin/**]\n[python: **.py]\n")
    _write(two_domains / "babel-admin.cfg", "[python: admin/**.py]\n")
    assert manager.generate_pot_file()
    assert manager._last_generate_base_error is None
    text = pot.read_text(encoding="utf-8")
    assert "Main text" in text and "Admin text" not in text

    manager.set_pot_domain("admin")
    assert manager.generate_pot_file()
    text = (two_domains / "locale" / "admin.pot").read_text(encoding="utf-8")
    assert "Admin text" in text and "Main text" not in text


def test_empty_pot_file_can_be_loaded_and_generated(tmp_path):
    _project(tmp_path, base={"Hello": "Bonjour"})
    _write(tmp_path / "locale" / "admin.pot", "")
    _write(tmp_path / "admin" / "views.py", '_("Admin text")\n')
    _write(tmp_path / "babel-admin.cfg", "[python: admin/**.py]\n")
    manager = PythonI18NManager(str(tmp_path))
    manager.set_pot_domain("admin")
    assert manager.manage_translations().action_successful
    assert manager.generate_pot_file()
    manager.manage_translations()
    assert _msgids(manager) == {"Admin text"}


def test_bulk_analysis_covers_all_pot_files(two_domains, monkeypatch):
    analyzer = BulkPotAnalyzer(FakeSettingsManager())
    manager = I18NManager(str(two_domains), project_type=ProjectType.PYTHON)
    manager.manage_translations()
    monkeypatch.setattr(analyzer, "_get_or_create_manager", lambda path: manager)
    result = analyzer.analyze_project(str(two_domains))
    assert result.error_message is None
    assert result.total_translations == 3
    assert result.missing_translations_count == 1
    assert result.locales_with_missing == ["fr"]
    # Neither has a configuration, so neither is generated.
    assert not result.base_was_modified

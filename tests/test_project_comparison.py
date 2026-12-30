"""Tests for i18n.project_comparison, with gettext projects in a temp folder."""

import os
from pathlib import Path

import pytest

from cli_helpers import entry, gettext_project
from i18n.project_comparison import (
    ComparisonStatus, ProjectCatalogs, compare, name_projects, references_of, search,
)
from test_utils import isolated_settings_and_cache_env
from utils.settings_manager import SettingsManager


@pytest.fixture
def settings():
    with isolated_settings_and_cache_env(prefix=".tmp_project_comparison_", base_dir=Path(__file__).parent):
        yield SettingsManager()


def _catalogs(settings, *projects):
    return ProjectCatalogs(settings, [str(project) for project in projects])


def _compare(catalogs, name, msgid, targets, **options):
    catalog = catalogs.get(name)
    return compare(catalogs, name, references_of(catalog, catalog.find([msgid])), targets, **options)


def test_projects_with_the_same_folder_name_get_different_names():
    paths = [os.path.join("a", "app"), os.path.join("b", "app"), os.path.join("c", "site")]
    assert name_projects(paths) == {"a/app": paths[0], "b/app": paths[1], "site": paths[2]}


def test_each_project_has_the_status_of_its_text(settings, tmp_path):
    projects = [
        gettext_project(tmp_path / "ref", de={"Save": "Sichern"}),
        gettext_project(tmp_path / "same", de={"Save": "Sichern"}),
        gettext_project(tmp_path / "old", de={"Save": "Speichern"}),
        gettext_project(tmp_path / "empty", de={"Save": ""}),
        gettext_project(tmp_path / "french", fr={"Save": "Enregistrer"}),
        gettext_project(tmp_path / "other", de={"Open": "Öffnen"}),
    ]
    names = ["same", "old", "empty", "french", "other"]
    result = _compare(_catalogs(settings, *projects), "ref", "Save", names)
    assert {row.project: row.status for row in result.rows} == {
        "same": ComparisonStatus.SAME,
        "old": ComparisonStatus.DIFFERENT,
        "empty": ComparisonStatus.MISSING,
        "french": ComparisonStatus.NO_LOCALE,
        "other": ComparisonStatus.NO_MESSAGE,
    }
    assert {row.project for row in result.rows if row.is_applicable} == {"old", "empty"}
    assert result.compared == names


def test_absent_messages_can_be_left_out(settings, tmp_path):
    catalogs = _catalogs(
        settings,
        gettext_project(tmp_path / "ref", de={"Save": "Sichern"}),
        gettext_project(tmp_path / "other", de={"Open": "Öffnen"}),
    )
    assert _compare(catalogs, "ref", "Save", ["other"], with_absent=False).rows == []


def test_a_fuzzy_translation_is_neither_a_reference_nor_the_same(settings, tmp_path):
    projects = [gettext_project(tmp_path / name, de={"Save": "Sichern"}) for name in ("ref", "fuzzy")]
    po = projects[1] / "locale" / "de" / "LC_MESSAGES" / "base.po"
    po.write_text(
        po.read_text(encoding="utf-8").replace('msgid "Save"', '#, fuzzy\nmsgid "Save"'), encoding="utf-8"
    )
    catalogs = _catalogs(settings, *projects)
    assert [row.status for row in _compare(catalogs, "ref", "Save", ["fuzzy"]).rows] == [
        ComparisonStatus.UNCONFIRMED
    ]
    fuzzy = catalogs.get("fuzzy")
    assert references_of(fuzzy, fuzzy.groups) == []


def test_a_project_that_cannot_be_read_is_reported(settings, tmp_path):
    (tmp_path / "broken").mkdir()
    catalogs = _catalogs(
        settings, gettext_project(tmp_path / "ref", de={"Save": "Sichern"}), tmp_path / "broken"
    )
    result = _compare(catalogs, "ref", "Save", ["broken"])
    assert list(result.errors) == ["broken"]
    assert result.rows == [] and result.compared == []


def test_a_changed_file_is_read_again(settings, tmp_path):
    project = gettext_project(tmp_path / "app", de={"Save": "Speichern"})
    catalogs = _catalogs(settings, project)
    first = catalogs.get("app")
    assert catalogs.get("app") is first
    po = project / "locale" / "de" / "LC_MESSAGES" / "base.po"
    po.write_text(
        po.read_text(encoding="utf-8").replace(entry("Save", "Speichern"), entry("Save", "Sichern")),
        encoding="utf-8",
    )
    catalog = catalogs.get("app")
    assert [group.get_translation("de") for group in catalog.groups] == ["Sichern"]


def test_search_finds_source_and_translation_in_any_case(settings, tmp_path):
    catalog = _catalogs(
        settings, gettext_project(tmp_path / "app", de={"Save": "Speichern", "Save as": "Speichern unter"})
    ).get("app")
    assert {hit.key.msgid: hit.rank for hit in search("app", catalog, "save")} == {"Save": 0, "Save as": 1}
    hits = search("app", catalog, "UNTER")
    assert [(hit.key.msgid, dict(hit.texts)) for hit in hits] == [("Save as", {"de": "Speichern unter"})]
    assert search("app", catalog, " ") == []


def test_a_message_with_plural_forms_is_not_missing(settings, tmp_path):
    projects = [
        gettext_project(tmp_path / "ref", de={"{0} file": "{0} Datei"}),
        gettext_project(tmp_path / "plural", de={"Save": "Sichern"}),
    ]
    with open(projects[1] / "locale" / "base.pot", "a", encoding="utf-8") as f:
        f.write('msgid "{0} file"\nmsgid_plural "{0} files"\nmsgstr[0] ""\nmsgstr[1] ""\n')
    catalogs = _catalogs(settings, *projects)
    row, = _compare(catalogs, "ref", "{0} file", ["plural"]).rows
    assert row.status == ComparisonStatus.PLURAL_FORMS and not row.is_applicable
    catalog = catalogs.get("plural")
    assert [reference.source for reference in references_of(catalog, catalog.groups)] == ["Save"]
    assert [hit.has_plural for hit in search("plural", catalog, "file")] == [True]

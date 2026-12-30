"""Tests for changes that the model of the chat proposes, with a scripted model."""

import json
import shutil
from pathlib import Path

import pytest

from cli_helpers import files, gettext_project
from i18n.project_comparison import ProjectCatalogs, copy_catalog, read_catalog
from i18n.translation_chat import TranslationChat
from i18n.translation_checks import AnswerChecker
from test_translation_chat import ScriptedLlm
from test_utils import isolated_settings_and_cache_env
from utils.settings_manager import SettingsManager

PLURAL = 'msgid "{0} file"\nmsgid_plural "{0} files"\nmsgstr[0] ""\nmsgstr[1] ""\n'


@pytest.fixture
def settings():
    with isolated_settings_and_cache_env(prefix=".tmp_chat_changes_", base_dir=Path(__file__).parent):
        yield SettingsManager()


@pytest.fixture
def project(tmp_path):
    root = gettext_project(
        tmp_path / "app",
        de={"Save": "Speichern", "Hello {0}": "Hallo {0}", "Open": ""}, fr={"Save": "Sauver"},
    )
    with open(root / "locale" / "base.pot", "a", encoding="utf-8") as f:
        f.write(PLURAL)
    return root


class Conversation:
    """A chat with ``project`` open. ``others`` are further projects."""

    def __init__(self, settings, project, *others):
        self.path = str(project)
        self.manager = read_catalog(self.path, settings).manager
        self.catalogs = ProjectCatalogs(settings, [self.path, *map(str, others)])
        self.chat = TranslationChat(self.catalogs)
        self.reopen()

    def reopen(self):
        self.catalogs.set_open(copy_catalog(self.path, self.manager))

    def ask(self, *queries, proposals=()):
        """Rows of the proposed changes and the result of the last query."""
        llm = ScriptedLlm(*queries, {"answer": "ok"})
        answer = self.chat.ask(llm, "?", self.path, proposals, checker=AnswerChecker("en"))
        return answer.changes.rows if answer.changes else [], llm.last_result()


@pytest.fixture
def conversation(settings, project):
    return Conversation(settings, project)


def _read(*msgids):
    return {"query": "read", "msgids": list(msgids)}


def _change(**item):
    return {"query": "change", "changes": [{"id": "m1", "locale": "de", "reason": "Better.", **item}]}


def test_a_change_is_only_proposed(conversation, project):
    before = files(project)
    rows, result = conversation.ask(_read("Save"), _change(text="Sichern"))
    assert [(r["locale"], r["msgid"], r["current"], r["proposed"], r["note"]) for r in rows] == [
        ("de", "Save", "Speichern", "Sichern", "Better.")
    ]
    assert result == {"collected": 1, "waiting_for_confirmation": 1}
    assert files(project) == before
    assert "Sichern" not in [g.get_translation("de") for g in conversation.manager.translations.values()]


def test_a_missing_translation_can_be_added(conversation):
    rows, _result = conversation.ask(_read("Open"), _change(text="Öffnen"))
    assert [(row["current"], row["proposed"]) for row in rows] == [("", "Öffnen")]


@pytest.mark.parametrize("item", [
    {"text": ""},
    {"text": "Speichern"},
    {"text": "Sichern", "reason": ""},
    {"text": "Sichern", "id": "m9"},
    {"text": "Save it", "locale": "en"},
    {"text": "Guardar", "locale": "es"},
    {"from_project": "unknown"},
])
def test_impossible_changes_are_rejected(conversation, item):
    rows, result = conversation.ask(_read("Save"), _change(**item))
    assert rows == []
    assert result["rejected"][0]["problems"]


def test_a_text_has_to_be_read_in_its_language(conversation):
    read = {**_read("Save"), "locales": ["fr"]}
    rows, result = conversation.ask(read, _change(text="Sichern"))
    assert rows == [] and result["rejected"]


def test_a_failed_check_is_reported_and_can_be_corrected(conversation):
    failing, corrected = _change(text="Guten Tag"), _change(text="Guten Tag, {0}")
    rows, result = conversation.ask(_read("Hello {0}"), failing)
    assert result["rejected"][0]["problems"]
    # It stays in the list, where the preview shows it unchecked.
    assert [row["proposed"] for row in rows] == ["Guten Tag"]
    rows, _result = conversation.ask(_read("Hello {0}"), failing, corrected)
    assert [row["proposed"] for row in rows] == ["Guten Tag, {0}"]


def test_a_text_changed_after_reading_has_to_be_read_again(conversation):
    conversation.ask(_read("Save"))
    group = next(g for g in conversation.manager.translations.values() if g.key.msgid == "Save")
    group.add_translation("de", "Ablegen")
    conversation.reopen()
    rows, result = conversation.ask(_change(text="Sichern"))
    assert rows == [] and result["rejected"]
    rows, _result = conversation.ask(_read("Save"), _change(text="Sichern"))
    assert [row["current"] for row in rows] == ["Ablegen"]


def test_messages_with_plural_forms_are_not_given_out(conversation):
    _rows, result = conversation.ask(_read("{0} file"))
    assert result["messages"] == []


def test_a_text_can_be_taken_from_another_project(settings, project, tmp_path):
    long_text = "Sichern " * 60 + "Ende"
    other = gettext_project(tmp_path / "other", de={"Save": long_text})
    rows, _result = Conversation(settings, project, other).ask(_read("Save"), _change(from_project="other"))
    assert [row["proposed"] for row in rows] == [long_text]


def test_a_review_proposal_can_be_taken_over(conversation):
    proposal = {"locale": "de", "msgctxt": "", "msgid": "Save", "source": "Save", "current": "Speichern",
                "proposed": "Sichern", "note": "Terminology"}
    rows, _result = conversation.ask(
        {"query": "change", "changes": [{"proposal": "p1"}]}, proposals=[proposal]
    )
    assert [(row["proposed"], row["note"]) for row in rows] == [("Sichern", "Terminology")]


def test_nothing_can_be_changed_without_an_open_project(conversation):
    conversation.ask(_read("Save"))
    conversation.catalogs.set_open(None)
    rows, result = conversation.ask(_change(text="Sichern"))
    assert rows == [] and "error" in result


def test_an_id_of_a_former_project_is_rejected(settings, project, tmp_path):
    other = gettext_project(tmp_path / "other", de={"Save": "Speichern"})
    conversation = Conversation(settings, project, other)
    conversation.ask(_read("Save"))
    conversation.catalogs.set_open(copy_catalog(str(other), read_catalog(str(other), settings).manager))
    rows, result = conversation.ask(_change(text="Sichern"))
    assert rows == [] and result["rejected"]


def test_long_results_are_continued(conversation):
    _rows, result = conversation.ask({"query": "read", "skip": 1})
    assert result["found"] == 3 and len(result["messages"]) == 2
    assert "continue_with_skip" not in result


def test_messages_are_found_by_the_file_that_uses_them(settings, project):
    pot = project / "locale" / "base.pot"
    pot.write_text(
        pot.read_text(encoding="utf-8").replace('msgid "Open"', '#: ui/dialog.py:3\nmsgid "Open"'), encoding="utf-8"
    )
    conversation = Conversation(settings, project)
    _rows, result = conversation.ask({"query": "read", "used_in": "dialog"})
    assert [message["source"] for message in result["messages"]] == ["Open"]
    _rows, result = conversation.ask({"query": "read", "used_in": "nowhere"})
    assert result["places"] == ["ui/dialog.py"]


def test_the_model_learns_what_became_of_its_changes(conversation):
    rows, _result = conversation.ask(_read("Save"), _change(text="Sichern"))
    conversation.chat.report_changes([(rows[0], "discarded by the user")])
    for expected in (True, False):
        llm = ScriptedLlm({"answer": "ok"})
        conversation.chat.ask(llm, "next", conversation.path)
        assert ("discarded by the user" in llm.conversations[0][-1][1]) is expected


def test_rails_texts_can_be_changed_but_not_lists(settings, tmp_path):
    root = tmp_path / "rails"
    shutil.copytree(Path(__file__).parent / "assets" / "mock_ruby_project", root)
    for locale, names in (("en", '["Mon", "Tue"]'), ("es", '["lun", "mar"]')):
        with open(root / "config" / "locales" / f"{locale}.yml", "a", encoding="utf-8") as f:
            f.write(f"    days: {names}\n")
    conversation = Conversation(settings, root)
    rows, _result = conversation.ask(_read("Title"), _change(locale="es", text="Título"))
    assert [(row["current"], row["proposed"]) for row in rows] == [("Titulo", "Título")]
    _rows, result = conversation.ask({"query": "read"})
    days = next(message for message in result["messages"] if "days" in json.dumps(message))
    assert "es" not in days["translations"]
    rows, result = conversation.ask(_change(id=days["id"], locale="es", text="lunes"))
    assert rows == [] and result["rejected"]


def test_an_unreadable_project_rejects_only_its_own_change(settings, project, tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    change = {"query": "change", "changes": [
        {"id": "m1", "locale": "fr", "text": "Enregistrer", "reason": "Better."},
        {"id": "m1", "locale": "de", "from_project": "empty", "reason": "Better."},
    ]}
    rows, result = Conversation(settings, project, empty).ask(_read("Save"), change)
    assert [row["proposed"] for row in rows] == ["Enregistrer"]
    assert result["collected"] == 1 and len(result["rejected"]) == 1


def test_messages_are_read_by_a_text_they_contain(conversation):
    _rows, result = conversation.ask({"query": "read", "text": "hallo"})
    assert [message["source"] for message in result["messages"]] == ["Hello {0}"]
    _rows, result = conversation.ask({"query": "read", "text": "file"})
    assert result["messages"] == [] and result["left_out_with_plural_forms"] == 1


def test_changes_can_share_a_reason(conversation):
    rows, _result = conversation.ask(_read("Save", "Open"), {"query": "change", "reason": "Shared.", "changes": [
        {"id": "m1", "locale": "de", "text": "Sichern"},
        {"id": "m2", "locale": "de", "text": "Öffnen", "reason": "Own."},
    ]})
    assert [row["note"] for row in rows] == ["Shared.", "Own."]

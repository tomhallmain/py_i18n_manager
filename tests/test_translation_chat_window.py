"""Tests for ui.translation_chat_window: what is written when rows of a comparison are applied."""

import os
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PyQt6.QtWidgets")
from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QApplication, QDialog, QMessageBox

from cli_helpers import gettext_project
from i18n.chat_changes import ProposedChanges
from i18n.project_comparison import ProjectCatalogs, compare, read_catalog, references_of
from i18n.translation_group import TranslationKey
from test_utils import isolated_settings_and_cache_env
from ui import translation_chat_window
from ui.translation_chat_window import OpenProject, TranslationChatWindow, UnsavedEdits
from utils.settings_manager import SettingsManager


@pytest.fixture(scope="module")
def app():
    # Held for the whole module: without a reference the application would be destroyed after a
    # test, while windows of that test still wait for their deletion.
    return QApplication.instance() or QApplication([])


@pytest.fixture
def settings():
    with isolated_settings_and_cache_env(prefix=".tmp_chat_window_", base_dir=Path(__file__).parent):
        yield SettingsManager()


@pytest.fixture
def projects(tmp_path):
    return [
        gettext_project(tmp_path / "ref", de={"Save": "Sichern"}),
        gettext_project(tmp_path / "old", de={"Save": "Speichern"}),
    ]


@pytest.fixture
def make_window(app, settings, projects):
    windows = []

    def make(open_project=OpenProject()):
        window = TranslationChatWindow(None, settings, lambda: open_project)
        windows.append(window)
        catalogs = ProjectCatalogs(settings, [str(project) for project in projects])
        ref = catalogs.get("ref")
        window._show_comparison(compare(catalogs, "ref", references_of(ref, ref.groups), ["old"]))
        window._table.selectAll()
        return window

    yield make
    # No processEvents() here: it would also run events that windows of other tests left behind.
    for window in windows:
        window.close()
        window.deleteLater()


def _apply(window, result=QDialog.DialogCode.Accepted):
    with patch.object(translation_chat_window.CorrectionPreviewDialog, "exec", return_value=result), \
            patch.object(QMessageBox, "information"), patch.object(QMessageBox, "warning") as warning:
        window._on_apply()
    warning.assert_not_called()


def _po(project):
    return (project / "locale" / "de" / "LC_MESSAGES" / "base.po").read_text(encoding="utf-8")


def test_accepted_rows_are_written_to_a_project_that_is_not_open(make_window, projects):
    window = make_window()
    assert window._apply_btn.isEnabled()
    _apply(window)
    assert "Sichern" in _po(projects[1])
    assert not any(row.is_applicable for row in window._model.rows)


def test_nothing_is_written_when_the_preview_is_cancelled(make_window, projects):
    before = _po(projects[1])
    window = make_window()
    _apply(window, QDialog.DialogCode.Rejected)
    assert _po(projects[1]) == before
    assert any(row.is_applicable for row in window._model.rows)


def test_changes_to_the_open_project_go_through_the_main_window(make_window, projects, settings):
    path = str(projects[1])
    before = _po(projects[1])
    window = make_window(OpenProject(path, read_catalog(path, settings).manager))
    updated = MagicMock()
    window.translation_updated.connect(updated)
    _apply(window)
    (locale, changes), _kwargs = updated.call_args
    assert locale == "de"
    assert [(key.msgid, text) for key, text in changes] == [("Save", "Sichern")]
    assert _po(projects[1]) == before


def _send(window):
    """Send a question; returns the worker that would answer it, or None."""
    window._input.setPlainText("question")
    with patch.object(translation_chat_window, "ChatWorker") as worker:
        window._on_send()
    return worker.return_value if worker.called else None


def test_the_open_project_is_read_from_memory(make_window, projects, settings):
    path = str(projects[1])
    settings.save_last_project(path)
    manager = read_catalog(path, settings).manager
    group = next(iter(manager.translations.values()))
    group.add_translation("de", "not written yet")
    window = make_window(OpenProject(path, manager))
    worker = _send(window)
    worker.start.assert_called_once()
    # Later changes do not reach the copy that the other thread reads.
    group.add_translation("de", "later")
    assert [g.get_translation("de") for g in window._catalogs.get("old").groups] == ["not written yet"]
    window._on_worker_finished()
    assert [g.get_translation("de") for g in window._catalogs.get("old").groups] == ["Speichern"]


def test_no_question_is_sent_while_the_open_project_is_processed(make_window, projects):
    window = make_window(OpenProject(str(projects[1]), None, is_busy=True))
    assert _send(window) is None
    assert window._input.toPlainText() == "question"


def test_a_question_can_have_several_lines(make_window):
    window = make_window()
    with patch.object(translation_chat_window, "ChatWorker") as worker:
        window._input.setPlainText("first\n\nsecond\u00a0!\n")
        window._on_send()
    assert worker.call_args.args[2] == "first\n\nsecond\u00a0!"
    assert window._input.toPlainText() == ""


def test_enter_sends_and_shift_enter_starts_a_new_line(make_window):
    window = make_window()
    sent = MagicMock()
    window._input.submitted.disconnect()
    window._input.submitted.connect(lambda: sent())

    def press(modifiers):
        window._input.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, modifiers, "\r"))

    window._input.setPlainText("text")
    press(Qt.KeyboardModifier.ShiftModifier)
    sent.assert_not_called()
    assert "\n" in window._input.toPlainText()
    text = window._input.toPlainText()
    press(Qt.KeyboardModifier.NoModifier)
    sent.assert_called_once()
    assert window._input.toPlainText() == text


def _proposing_window(make_window, project, settings, unsaved=UnsavedEdits()):
    """A window with one proposed change to the open project; returns also the collected updates."""
    path = str(project)
    manager = read_catalog(path, settings).manager
    window = make_window(OpenProject(path, manager))
    window._unsaved_edits = lambda: unsaved
    window._changes = ProposedChanges(path, manager.get_pot_domain(), [{
        "locale": "de", "msgctxt": "", "msgid": "Save", "source": "Save", "current": "Speichern",
        "proposed": "Ablegen", "severity": "", "note": "Reason",
    }])
    window._update_controls()
    updates = []
    window.translation_updated.connect(lambda *args: updates.append(args))
    return window, manager, updates


def _review(window, result=QDialog.DialogCode.Accepted):
    with patch.object(translation_chat_window.CorrectionPreviewDialog, "exec", return_value=result) as dialog, \
            patch.object(QMessageBox, "warning"):
        window._review_changes()
    return dialog


def test_confirmed_changes_are_sent_to_the_main_window(make_window, projects, settings):
    window, _manager, updates = _proposing_window(make_window, projects[1], settings)
    _review(window)
    (locale, changes), = updates
    assert (locale, [(key.msgid, text) for key, text in changes]) == ("de", [("Save", "Ablegen")])
    assert window._changes is None
    assert "applied: 1" in window._chat._change_report


def test_unconfirmed_changes_are_kept_and_not_applied(make_window, projects, settings):
    window, _manager, updates = _proposing_window(make_window, projects[1], settings)
    _review(window, QDialog.DialogCode.Rejected)
    assert updates == [] and window._changes is not None
    assert not window._review_btn.isHidden()


def test_changes_are_dropped_when_another_project_is_open(make_window, projects, settings):
    window, _manager, updates = _proposing_window(make_window, projects[1], settings)
    window._open_project = lambda: OpenProject(str(projects[0]))
    assert not _review(window).called
    assert updates == [] and window._changes is None


def test_a_translation_being_edited_elsewhere_is_left_alone(make_window, projects, settings):
    edits = UnsavedEdits(frozenset({(TranslationKey("Save"), "de")}))
    window, _manager, updates = _proposing_window(make_window, projects[1], settings, edits)
    _review(window)
    assert updates == []
    assert "not applied" in window._chat._change_report


def test_unsaved_outstanding_items_come_first(make_window, projects, settings):
    window, _manager, updates = _proposing_window(
        make_window, projects[1], settings, UnsavedEdits(must_be_saved_first=True)
    )
    assert not _review(window).called
    assert updates == [] and window._changes is not None


def test_a_text_changed_during_the_preview_is_not_overwritten(make_window, projects, settings):
    window, manager, updates = _proposing_window(make_window, projects[1], settings)

    def change_text(_dialog):
        next(iter(manager.translations.values())).add_translation("de", "Anders")
        return QDialog.DialogCode.Accepted

    with patch.object(translation_chat_window.CorrectionPreviewDialog, "exec", change_text):
        window._review_changes()
    assert updates == []
    assert "not applied" in window._chat._change_report


def test_only_checked_changes_are_applied(make_window, settings, tmp_path):
    root = gettext_project(tmp_path / "app", de={"Save": "Speichern", "Hello {0}": "Hallo {0}"})
    window, _manager, updates = _proposing_window(make_window, root, settings)
    # Without the placeholder, the check fails and the row is not checked.
    window._changes.rows.append({
        "locale": "de", "msgctxt": "", "msgid": "Hello {0}", "source": "Hello {0}", "current": "Hallo {0}",
        "proposed": "Guten Tag", "severity": "", "note": "Reason",
    })
    _review(window)
    (_locale, changes), = updates
    assert [(key.msgid, text) for key, text in changes] == [("Save", "Ablegen")]
    assert "discarded by the user: 1" in window._chat._change_report

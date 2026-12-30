"""Tests for the preview and the import of correction lists."""

import os
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QDialog, QHeaderView, QMessageBox, QTableWidget

from i18n.correction_list import compare_rows, read_rows
from i18n.translation_checks import AnswerChecker
from i18n.translation_group import TranslationGroup
from test_utils import in_own_process, isolated_settings_and_cache_env
from ui.frozen_table_widget import FrozenTableWidget
from ui.translation_windows.correction_preview import CorrectionPreviewDialog

_MODULE = "ui.translation_windows.correction_list_import"
_CONTENT = (
    "locale\tmsgctxt\tmsgid\tcurrent\tproposed\n"
    "de\t\tOpen {0}\tAuf {0}\t{0} öffnen\n"
    "de\t\tClose {0}\tZu {0}\tSchließen\n"
    "de\t\tSave\talt\tSichern\n"
    "de\tbroken\n"
).encode("utf-8")


@pytest.fixture(scope="module", autouse=True)
def app():
    yield QApplication.instance() or QApplication([])


def _translations():
    translations = {}
    for msgid, text in (("Open {0}", "Auf {0}"), ("Close {0}", "Zu {0}"), ("Save", "Speichern")):
        group = TranslationGroup(msgid, is_in_base=True)
        group.add_translation("de", text)
        translations[group.key] = group
    return translations


def _dialog():
    rows, errors = read_rows(_CONTENT)
    corrections = compare_rows(rows, _translations(), ["de"], AnswerChecker("en"))
    return CorrectionPreviewDialog(None, corrections, errors)


def test_only_applicable_and_failed_rows_can_be_checked():
    dialog = _dialog()
    model = dialog.table.model
    role = Qt.ItemDataRole.CheckStateRole
    assert [model.data(model.index(row, 0), role) for row in range(3)] == [
        Qt.CheckState.Checked, Qt.CheckState.Unchecked, None
    ]
    assert [c.row["msgid"] for c in dialog.selected()] == ["Open {0}"]
    assert model.setData(model.index(1, 0), Qt.CheckState.Checked.value, role)
    assert not model.setData(model.index(2, 0), Qt.CheckState.Checked.value, role)
    assert len(dialog.selected()) == 2
    for row in range(2):
        model.setData(model.index(row, 0), Qt.CheckState.Unchecked.value, role)
    assert not dialog.apply_button.isEnabled()


def test_status_filter_keeps_the_selection():
    dialog = _dialog()
    status_filter, proxy = dialog.table.filters["status"], dialog.table.proxy
    assert proxy.rowCount() == 3
    status_filter.setCurrentIndex(status_filter.findData("differs"))
    assert proxy.rowCount() == 1
    assert len(dialog.selected()) == 1
    assert "5" in dialog.line_errors.toPlainText()


class TestWindow:
    def setup_method(self):
        self._env_ctx = isolated_settings_and_cache_env(prefix=".tmp_correction_list_import_")
        self._env_ctx.__enter__()
        from ui.translation_windows.all_translations_window import AllTranslationsWindow

        self.window = AllTranslationsWindow(parent=None, project_path=None)
        self.translations = _translations()
        self.window.load_data(self.translations, ["de"])
        self.updates = []
        self.window.translation_updated.connect(lambda *args: self.updates.append(args))

    def teardown_method(self):
        self.window.deleteLater()
        self._env_ctx.__exit__(None, None, None)

    def _import(self, path, code=QDialog.DialogCode.Accepted, reply=QMessageBox.StandardButton.No, save_as=""):
        with patch(f"{_MODULE}.QFileDialog.getOpenFileName", return_value=(str(path), "")), \
                patch(f"{_MODULE}.QFileDialog.getSaveFileName", return_value=(str(save_as), "")), \
                patch.object(CorrectionPreviewDialog, "exec", return_value=code) as preview, \
                patch.object(QMessageBox, "question", return_value=reply), \
                patch.object(QMessageBox, "information"), \
                patch.object(QMessageBox, "critical") as critical:
            self.window.import_btn.click()
        return preview, critical

    def _texts(self):
        return [group.get_translation("de") for group in self.translations.values()]

    def test_applies_the_checked_rows_and_saves_the_others(self, tmp_path):
        path, rest = tmp_path / "list.tsv", tmp_path / "rest.tsv"
        path.write_bytes(_CONTENT)
        self._import(path, reply=QMessageBox.StandardButton.Yes, save_as=rest)

        assert self._texts() == ["{0} öffnen", "Zu {0}", "Speichern"]
        assert self.window.table.item(0, 1).text() == "{0} öffnen"
        (locale, changes), = self.updates
        assert locale == "de" and changes == [(list(self.translations)[0], "{0} öffnen")]
        rows, errors = read_rows(rest.read_bytes())
        assert [row["msgid"] for row in rows] == ["Close {0}", "Save"] and errors == []

    @in_own_process
    def test_visible_table_does_not_measure_all_rows_for_each_cell(self):
        from ui.translation_windows.all_translations_window import AllTranslationsWindow

        row_count = 60
        translations = {}
        for number in range(row_count):
            group = TranslationGroup(f"Text {number}", is_in_base=True)
            group.add_translation("de", f"alt {number}")
            translations[group.key] = group
        measured = []

        def size_hint_for_row(table, row):
            measured.append(row)
            return QTableWidget.sizeHintForRow(table, row)

        # Before the window is created, so that Qt finds the override.
        with patch.object(FrozenTableWidget, "sizeHintForRow", size_hint_for_row):
            window = AllTranslationsWindow(parent=None, project_path=None)
            try:
                window.load_data(translations, ["de"])
                window.show()
                QApplication.processEvents()
                assert window.table.isVisible() and measured

                rows = [
                    {"locale": "de", "msgctxt": "", "msgid": key.msgid, "current": f"alt {number}",
                     "proposed": f"neu {number}"}
                    for number, key in enumerate(translations)
                ]
                corrections = compare_rows(rows, translations, ["de"], AnswerChecker("en"))
                actions = (
                    lambda: window._apply_corrections(corrections),
                    lambda: window.show_updated_texts("de", [(key, "anders") for key in translations]),
                )
                for action, text in zip(actions, ("neu 0", "anders")):
                    measured.clear()
                    action()
                    QApplication.processEvents()
                    assert window.table.item(0, 1).text() == text
                    # Several passes over the rows are fine, one per changed cell is not.
                    assert len(measured) < 10 * row_count
                mode = window.table.verticalHeader().sectionResizeMode(0)
                assert mode == QHeaderView.ResizeMode.ResizeToContents
            finally:
                window.close()
                window.deleteLater()

    def test_cancelled_preview_changes_nothing(self, tmp_path):
        path = tmp_path / "list.tsv"
        path.write_bytes(_CONTENT)
        self._import(path, code=QDialog.DialogCode.Rejected)
        assert self._texts() == ["Auf {0}", "Zu {0}", "Speichern"] and self.updates == []

    def test_unreadable_file_is_reported(self, tmp_path):
        path = tmp_path / "list.tsv"
        path.write_bytes(b"sprache\tmsgid\n")
        preview, critical = self._import(path)
        critical.assert_called_once()
        preview.assert_not_called()

    def test_unsaved_changes_have_to_be_saved_first(self, tmp_path):
        path = tmp_path / "list.tsv"
        path.write_bytes(_CONTENT)
        self.window.table.item(2, 1).setText("Sichern")
        preview, _critical = self._import(path)
        preview.assert_not_called()
        assert self.window.table.item(2, 1).text() == "Sichern"

    def test_confirmed_translation_is_saved_without_an_edit(self):
        key = list(self.translations)[2]
        self.translations[key].fuzzy_locales.add("de")
        updates = []
        self.window.translation_updated.connect(lambda *args: updates.append(args))
        self.window.confirm_translation(self.window.table.item(2, 1))
        with patch.object(QMessageBox, "information"):
            self.window.save_changes()
        assert updates == [("de", [(key, "Speichern")])]
        assert self.translations[key].fuzzy_locales == set()

    def test_texts_applied_elsewhere_do_not_count_as_edits(self):
        keys = list(self.translations)
        self.window.table.item(1, 1).setText("edited")
        changes = [(keys[0], "neu {0}"), (keys[1], "anders {0}")]
        self.window.show_updated_texts("de", changes)
        for key, text in changes:
            self.translations[key].add_translation("de", text)
        assert [self.window.table.item(row, 1).text() for row in range(3)] == ["neu {0}", "edited", "Speichern"]
        self.window.show_updated_texts("xx", changes)

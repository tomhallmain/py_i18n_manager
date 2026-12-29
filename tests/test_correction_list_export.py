"""Tests for the export of correction lists from the All Translations window."""

import os
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtWidgets import QApplication, QDialog, QMessageBox

from i18n.translation_group import TranslationGroup
from test_utils import isolated_settings_and_cache_env
from ui.translation_windows.correction_list_export import ExportLocalesDialog, export_correction_list

_MODULE = "ui.translation_windows.correction_list_export"


@pytest.fixture(scope="module", autouse=True)
def app():
    yield QApplication.instance() or QApplication([])


def _translations(text="Hallo"):
    group = TranslationGroup("Hello", is_in_base=True)
    group.add_translation("de", text)
    group.add_translation("fr", "Bonjour")
    return {group.key: group}


def _export(path, translations, code=QDialog.DialogCode.Accepted, locales=("de",)):
    with patch.object(ExportLocalesDialog, "exec", return_value=code), \
            patch.object(ExportLocalesDialog, "selected_locales", return_value=list(locales)), \
            patch(f"{_MODULE}.QFileDialog.getSaveFileName", return_value=(str(path or ""), "")) as save_dialog, \
            patch.object(QMessageBox, "information") as information, \
            patch.object(QMessageBox, "critical") as critical:
        export_correction_list(None, translations, ["de", "fr"], "en", None)
    return save_dialog, information, critical


def test_writes_the_chosen_locales(tmp_path):
    path = tmp_path / "list.tsv"
    _save_dialog, information, critical = _export(path, _translations())
    assert path.read_bytes() == (
        b"locale\tmsgctxt\tmsgid\tcurrent\tproposed\tseverity\tnote\n"
        b"de\t\tHello\tHallo\t\t\t\n"
    )
    information.assert_called_once()
    critical.assert_not_called()


def test_cancelling_writes_nothing(tmp_path):
    save_dialog, information, _critical = _export(
        tmp_path / "list.tsv", _translations(), code=QDialog.DialogCode.Rejected
    )
    save_dialog.assert_not_called()
    assert _export(None, _translations())[1].call_count == 0
    information.assert_not_called()
    assert list(tmp_path.iterdir()) == []


def test_failure_is_reported_and_keeps_the_old_file(tmp_path):
    path = tmp_path / "list.tsv"
    path.write_text("old", encoding="utf-8")
    _save_dialog, information, critical = _export(path, _translations("\ud800"))
    critical.assert_called_once()
    information.assert_not_called()
    assert path.read_text(encoding="utf-8") == "old"


def test_all_locales_are_selected_at_first():
    dialog = ExportLocalesDialog(None, ["de", "fr"])
    assert dialog.selected_locales() == ["de", "fr"]
    dialog.locale_list.item(0).setSelected(False)
    assert dialog.selected_locales() == ["fr"]


def test_window_exports_the_whole_catalog():
    from ui.translation_windows.all_translations_window import AllTranslationsWindow

    with isolated_settings_and_cache_env(prefix=".tmp_correction_list_export_"):
        window = AllTranslationsWindow(parent=None, project_path=None)
        try:
            with patch("ui.translation_windows.all_translations_window.export_correction_list") as export, \
                    patch.object(QMessageBox, "information") as information:
                window.export_btn.click()
                information.assert_called_once()
                export.assert_not_called()

                translations = _translations()
                window.load_data(translations, ["de", "fr"])
                window.table.setRowHidden(0, True)
                window.table.item(0, 1).setText("Hallo!")
                window.export_btn.click()
            args = export.call_args.args
            assert args[1] is translations and args[2] == ["de", "fr"]
            assert args[-1] is True  # unsaved changes
        finally:
            window.deleteLater()

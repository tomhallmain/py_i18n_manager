"""Export of the catalog as a correction list, for proofreading outside the app."""

import os
from typing import List, Optional, Sequence

from PyQt6.QtWidgets import (
    QDialog, QDialogButtonBox, QFileDialog, QLabel, QListWidget, QMessageBox, QVBoxLayout,
)

from i18n.correction_list import catalog_rows, format_rows
from utils.logging_setup import get_logger
from utils.translations import _

logger = get_logger("correction_list_export")


class ExportLocalesDialog(QDialog):
    """Choice of the locales to export; all are selected at first."""

    def __init__(self, parent, locales: Sequence[str], has_unsaved_changes: bool = False):
        super().__init__(parent)
        self.setWindowTitle(_("Export Correction List"))
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(_("Locales to export (Ctrl+click to select several):")))
        self.locale_list = QListWidget()
        self.locale_list.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.locale_list.addItems(locales)
        self.locale_list.selectAll()
        layout.addWidget(self.locale_list)
        hint = _("When you open the file in a spreadsheet, import all columns as text.")
        hint += "\n" + _(
            "Only the \"proposed\" column needs to be filled in; all other columns are optional or already filled in."
        )
        if has_unsaved_changes:
            hint += "\n" + _("Unsaved changes in the table are not exported.")
        hint_label = QLabel(hint)
        hint_label.setWordWrap(True)
        layout.addWidget(hint_label)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.locale_list.itemSelectionChanged.connect(
            lambda: ok_button.setEnabled(bool(self.selected_locales()))
        )

    def selected_locales(self) -> List[str]:
        """In the order of the list."""
        items = (self.locale_list.item(row) for row in range(self.locale_list.count()))
        return [item.text() for item in items if item.isSelected()]


def export_correction_list(
    parent, translations, locales: Sequence[str], default_locale: str, project_path: Optional[str],
    has_unsaved_changes: bool = False,
) -> None:
    """Ask for locales and file, then write the catalog as it is in memory."""
    dialog = ExportLocalesDialog(parent, locales, has_unsaved_changes)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return
    file_path, _filter = QFileDialog.getSaveFileName(
        parent,
        _("Export Correction List"),
        os.path.join(project_path or "", "correction_list.tsv"),
        _("TSV Files (*.tsv);;All Files (*)"),
    )
    if not file_path:
        return
    try:
        rows = catalog_rows(translations, dialog.selected_locales(), default_locale)
        # Encoded first, so that a text that cannot be encoded leaves an existing file as it is.
        content = format_rows(rows).encode("utf-8")
        with open(file_path, "wb") as f:
            f.write(content)
    except Exception as e:
        logger.error(_("Failed to export the correction list: {0}").format(e))
        QMessageBox.critical(parent, _("Export Failed"), _("Could not export TSV file:\n{0}").format(e))
        return
    logger.info(_("Exported {0} translation(s) to {1}").format(len(rows), file_path))
    QMessageBox.information(
        parent, _("Export Complete"), _("Exported {0} translation(s) to {1}").format(len(rows), file_path)
    )

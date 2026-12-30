"""Import of a correction list: file, preview, result."""

import os
from collections import Counter
from typing import Callable, List, Optional, Sequence

from PyQt6.QtWidgets import QDialog, QFileDialog, QMessageBox

from i18n.correction_list import (
    Correction, CorrectionListError, CorrectionStatus, compare_rows, format_rows, read_rows, rows_not_applied,
)
from i18n.translation_checks import AnswerChecker
from ui.translation_windows.correction_preview import CorrectionPreviewDialog
from utils.logging_setup import get_logger
from utils.translations import _

logger = get_logger("correction_list_import")


def import_correction_list(
    parent, translations, locales: Sequence[str], checker: AnswerChecker, project_path: Optional[str],
    apply: Callable[[List[Correction]], None],
) -> None:
    """Ask for a file, show the preview and call ``apply`` with the chosen corrections."""
    file_path, _filter = QFileDialog.getOpenFileName(
        parent, _("Import Correction List"), project_path or "", _("TSV Files (*.tsv);;All Files (*)")
    )
    if not file_path:
        return
    try:
        with open(file_path, "rb") as f:
            rows, line_errors = read_rows(f.read())
    except (OSError, CorrectionListError) as e:
        logger.error(_("Failed to read the correction list {0}: {1}").format(file_path, e))
        QMessageBox.critical(parent, _("Import Failed"), _("Could not read the correction list:\n{0}").format(e))
        return

    def compare(rows):
        return compare_rows(rows, translations, locales, checker)

    dialog = CorrectionPreviewDialog(
        parent, compare(rows), line_errors, intro=_("Correction list: {0}").format(file_path), compare=compare
    )
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return
    corrections, applied = dialog.corrections(), dialog.selected()
    apply(applied)
    logger.info(_("Applied {0} correction(s) from {1}").format(len(applied), file_path))

    remaining = rows_not_applied(corrections, applied)
    if ask_to_save_remaining(parent, summary(corrections, applied, len(line_errors)), len(remaining)):
        save_rows(
            parent, remaining, _("Save Rows Not Applied"), os.path.splitext(file_path)[0] + "_remaining.tsv"
        )


def summary(corrections: Sequence[Correction], applied: Sequence[Correction], unreadable: int) -> str:
    """The number of corrections applied, and of the others per status."""
    applied_ids = {id(correction) for correction in applied}
    others = Counter(correction.status for correction in corrections if id(correction) not in applied_ids)
    lines = [_("Applied: {0}").format(len(applied))]
    for status in CorrectionStatus:
        if others[status]:
            name = _("Not selected") if status == CorrectionStatus.APPLICABLE else status.get_translated_value()
            lines.append(f"{name}: {others[status]}")
    if unreadable:
        lines.append(_("Unreadable lines: {0}").format(unreadable))
    return "\n".join(lines)


def ask_to_save_remaining(parent, text: str, count: int) -> bool:
    """Show the result; if rows remain, whether the user wants to save them."""
    if not count:
        QMessageBox.information(parent, _("Import Complete"), text)
        return False
    reply = QMessageBox.question(
        parent,
        _("Import Complete"),
        text + "\n\n" + _("Save the {0} row(s) not applied, with the reason, as a new list?").format(count),
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    return reply == QMessageBox.StandardButton.Yes


def save_rows(parent, rows, title: str, suggested_path: str) -> None:
    """Ask for a file and save ``rows`` as a correction list."""
    file_path, _filter = QFileDialog.getSaveFileName(
        parent, title, suggested_path, _("TSV Files (*.tsv);;All Files (*)")
    )
    if not file_path:
        return
    try:
        content = format_rows(rows).encode("utf-8")
        with open(file_path, "wb") as f:
            f.write(content)
    except (OSError, UnicodeEncodeError) as e:
        logger.error(_("Failed to export the correction list: {0}").format(e))
        QMessageBox.critical(parent, _("Export Failed"), _("Could not export TSV file:\n{0}").format(e))

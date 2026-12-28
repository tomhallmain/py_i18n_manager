"""Confirmation shown before a write that would delete gettext plural forms."""

from typing import Dict

from PyQt6.QtWidgets import QMessageBox

from i18n.plural_forms import describe_plural_files
from utils.translations import _


def confirm_plural_loss(parent, plural_files: Dict[str, int]) -> bool:
    """Ask whether to write although the plural forms in ``plural_files`` are lost; defaults to No."""
    reply = QMessageBox.warning(
        parent,
        _("Plural Forms Would Be Lost"),
        _("These files contain plural forms (msgid_plural), which this application cannot preserve:\n\n"
          "{0}\n\n"
          "Writing the translation files deletes these forms. Write anyway?").format(
            describe_plural_files(plural_files),
        ),
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    return reply == QMessageBox.StandardButton.Yes

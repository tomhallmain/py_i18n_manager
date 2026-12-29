"""Confirmation shown before a write to files with gettext plural forms."""

from typing import Dict

from PyQt6.QtWidgets import QMessageBox

from i18n.plural_forms import describe_plural_files
from utils.translations import _


def confirm_plural_loss(parent, plural_files: Dict[str, int]) -> bool:
    """Ask whether to write although texts entered for the plural messages are lost; defaults to No."""
    reply = QMessageBox.warning(
        parent,
        _("Plural Forms Cannot Be Edited"),
        _("These files contain plural forms (msgid_plural), which this application cannot edit:\n\n"
          "{0}\n\n"
          "The forms are kept, but texts entered here for these messages are not saved. Write anyway?").format(
            describe_plural_files(plural_files),
        ),
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    return reply == QMessageBox.StandardButton.Yes

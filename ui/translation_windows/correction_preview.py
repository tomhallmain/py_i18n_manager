"""Preview of proposed translations, to choose which ones to apply."""

from typing import List, Sequence, Tuple

from PyQt6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt
from PyQt6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QLabel, QPlainTextEdit, QTableView, QVBoxLayout,
)

from i18n.correction_list import Correction, CorrectionStatus
from ui.app_style import AppStyle
from utils.translations import _

_STATUS_ROLE = Qt.ItemDataRole.UserRole


class CorrectionModel(QAbstractTableModel):
    """Corrections as rows. Applicable ones are checked at first."""

    def __init__(self, corrections: Sequence[Correction], parent=None):
        super().__init__(parent)
        self.corrections = list(corrections)
        self._checked = {
            row for row, correction in enumerate(self.corrections)
            if correction.status == CorrectionStatus.APPLICABLE
        }
        self._headers = [
            _("Status"), _("Locale"), _("Translation Key"), _("Original"), _("Text in the catalog"),
            _("Proposed"), _("Severity"), _("Note"),
        ]
        self._check_failed_color = AppStyle.get_translation_highlight_colors()["style"]

    def selected(self) -> List[Correction]:
        return [self.corrections[row] for row in sorted(self._checked)]

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.corrections)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._headers)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self._headers[section]
        return super().headerData(section, orientation, role)

    def _text(self, correction: Correction, column: int) -> str:
        row = correction.row
        return (
            correction.status.get_translated_value(), row["locale"], str(correction.key), correction.source,
            correction.catalog_text or "", row["proposed"], row.get("severity", ""), row.get("note", ""),
        )[column]

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        correction = self.corrections[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return self._text(correction, index.column())
        if role == Qt.ItemDataRole.ToolTipRole:
            return correction.reason() if index.column() == 0 else self._text(correction, index.column())
        if role == _STATUS_ROLE:
            return correction.status.value
        if role == Qt.ItemDataRole.BackgroundRole and correction.status == CorrectionStatus.CHECK_FAILED:
            return self._check_failed_color
        if role == Qt.ItemDataRole.CheckStateRole and index.column() == 0 and correction.is_selectable:
            return Qt.CheckState.Checked if index.row() in self._checked else Qt.CheckState.Unchecked
        return None

    def flags(self, index):
        flags = super().flags(index)
        if index.isValid() and index.column() == 0 and self.corrections[index.row()].is_selectable:
            flags |= Qt.ItemFlag.ItemIsUserCheckable
        return flags

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if (
            role != Qt.ItemDataRole.CheckStateRole or not index.isValid() or index.column() != 0
            or not self.corrections[index.row()].is_selectable
        ):
            return False
        if Qt.CheckState(value) == Qt.CheckState.Checked:
            self._checked.add(index.row())
        else:
            self._checked.discard(index.row())
        self.dataChanged.emit(index, index, [role])
        return True


class CorrectionPreviewDialog(QDialog):
    def __init__(self, parent, corrections: Sequence[Correction], line_errors: Sequence[Tuple[int, str]] = ()):
        super().__init__(parent)
        self.setWindowTitle(_("Preview of Corrections"))
        self.resize(1200, 700)
        layout = QVBoxLayout(self)

        self.model = CorrectionModel(corrections, self)
        self.proxy = QSortFilterProxyModel(self)
        self.proxy.setSourceModel(self.model)
        self.proxy.setFilterRole(_STATUS_ROLE)

        self.status_filter = QComboBox()
        self.status_filter.addItem(_("All ({0})").format(len(self.model.corrections)), None)
        for status in CorrectionStatus:
            count = sum(correction.status == status for correction in self.model.corrections)
            if count:
                self.status_filter.addItem(f"{status.get_translated_value()} ({count})", status.value)
        self.status_filter.currentIndexChanged.connect(self._apply_filter)
        layout.addWidget(self.status_filter)

        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setStretchLastSection(True)
        for column, width in enumerate((170, 60, 200, 220, 220, 220, 70)):
            self.table.setColumnWidth(column, width)
        layout.addWidget(self.table)

        if line_errors:
            layout.addWidget(QLabel(_("Lines that could not be read ({0}):").format(len(line_errors))))
            self.line_errors = QPlainTextEdit(
                "\n".join(_("Line {0}: {1}").format(number, reason) for number, reason in line_errors)
            )
            self.line_errors.setReadOnly(True)
            self.line_errors.setMaximumHeight(110)
            layout.addWidget(self.line_errors)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.apply_button = buttons.addButton("", QDialogButtonBox.ButtonRole.AcceptRole)
        self.apply_button.setStyleSheet(AppStyle.get_write_action_button_css())
        # Enter must not write the files by accident.
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.model.dataChanged.connect(self._update_apply_button)
        self._update_apply_button()

    def selected(self) -> List[Correction]:
        """The checked corrections, including those hidden by the filter."""
        return self.model.selected()

    def _apply_filter(self):
        status = self.status_filter.currentData()
        self.proxy.setFilterRegularExpression(f"^{status}$" if status else "")

    def _update_apply_button(self, *_args):
        count = len(self.selected())
        self.apply_button.setText(_("Apply and save ({0})").format(count))
        self.apply_button.setEnabled(count > 0)

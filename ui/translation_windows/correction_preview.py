"""Table of proposed translations, and the preview of an import that uses it."""

from collections import Counter
from typing import List, Optional, Sequence, Tuple

from PyQt6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt
from PyQt6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QPlainTextEdit, QTableView,
    QVBoxLayout, QWidget,
)

from i18n.catalog_review_findings import SEVERITIES, severity_name
from i18n.correction_list import Correction, CorrectionStatus
from ui.app_style import AppStyle
from utils.translations import _


def _severity_text(severity: str) -> str:
    # An imported list can have severities of its own.
    return severity_name(severity) if severity in SEVERITIES else severity


class CorrectionModel(QAbstractTableModel):
    """Corrections as rows. If they are checkable, the applicable ones are checked at first."""

    def __init__(self, corrections: Sequence[Correction] = (), checkable: bool = False, parent=None):
        super().__init__(parent)
        self._checkable = checkable
        self._set(corrections)
        self._headers = [
            _("Status"), _("Locale"), _("Translation Key"), _("Original"), _("Text in the catalog"),
            _("Proposed"), _("Severity"), _("Note"),
        ]
        self._check_failed_color = AppStyle.get_translation_highlight_colors()["style"]

    def _set(self, corrections: Sequence[Correction]) -> None:
        self.corrections = list(corrections)
        self._checked = {
            row for row, correction in enumerate(self.corrections)
            if self._checkable and correction.status == CorrectionStatus.APPLICABLE
        }

    def set_corrections(self, corrections: Sequence[Correction]) -> None:
        if corrections and len(corrections) == len(self.corrections):
            # Keeps the scroll position when only the status of the rows changes.
            self._set(corrections)
            last = self.index(self.rowCount() - 1, self.columnCount() - 1)
            self.dataChanged.emit(self.index(0, 0), last)
            return
        self.beginResetModel()
        self._set(corrections)
        self.endResetModel()

    def remove(self, corrections: Sequence[Correction]) -> None:
        """Remove rows of a model that is not checkable."""
        removed = {id(correction) for correction in corrections}
        for row in reversed(range(len(self.corrections))):
            if id(self.corrections[row]) in removed:
                self.beginRemoveRows(QModelIndex(), row, row)
                del self.corrections[row]
                self.endRemoveRows()

    def _is_checkable(self, index) -> bool:
        return (
            self._checkable and index.isValid() and index.column() == 0
            and self.corrections[index.row()].is_selectable
        )

    def checked(self) -> List[Correction]:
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
            correction.catalog_text or "", row["proposed"],
            _severity_text(row.get("severity", "")), row.get("note", ""),
        )[column]

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        correction = self.corrections[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return self._text(correction, index.column())
        if role == Qt.ItemDataRole.ToolTipRole:
            return correction.reason() if index.column() == 0 else self._text(correction, index.column())
        if role == Qt.ItemDataRole.BackgroundRole and correction.status == CorrectionStatus.CHECK_FAILED:
            return self._check_failed_color
        if role == Qt.ItemDataRole.CheckStateRole and self._is_checkable(index):
            return Qt.CheckState.Checked if index.row() in self._checked else Qt.CheckState.Unchecked
        return None

    def flags(self, index):
        flags = super().flags(index)
        if self._is_checkable(index):
            flags |= Qt.ItemFlag.ItemIsUserCheckable
        return flags

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if role != Qt.ItemDataRole.CheckStateRole or not self._is_checkable(index):
            return False
        if Qt.CheckState(value) == Qt.CheckState.Checked:
            self._checked.add(index.row())
        else:
            self._checked.discard(index.row())
        self.dataChanged.emit(index, index, [role])
        return True


class _FilterProxy(QSortFilterProxyModel):
    """Shows the corrections that have the wanted value in each filtered field."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._wanted = {}

    def set_filter(self, field: str, value: Optional[str]) -> None:
        if self._wanted.get(field) == value:
            return
        self._wanted.pop(field, None)
        if value is not None:
            self._wanted[field] = value
        self.invalidate()

    def filterAcceptsRow(self, source_row, source_parent):
        correction = self.sourceModel().corrections[source_row]
        return all(filter_value(correction, field) == value for field, value in self._wanted.items())


def filter_value(correction: Correction, field: str) -> str:
    return correction.status.value if field == "status" else correction.row.get(field, "")


class CorrectionTable(QWidget):
    """The corrections with filters for status, locale, severity and kind."""

    def __init__(self, corrections: Sequence[Correction] = (), checkable: bool = False, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.model = CorrectionModel(corrections, checkable, self)
        self.proxy = _FilterProxy(self)
        self.proxy.setSourceModel(self.model)

        self.filters = {}
        filter_row = QHBoxLayout()
        for field in ("status", "locale", "severity", "kind"):
            combo = QComboBox()
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
            combo.currentIndexChanged.connect(
                lambda _index, field=field, combo=combo: self.proxy.set_filter(field, combo.currentData())
            )
            self.filters[field] = combo
            filter_row.addWidget(combo)
        filter_row.addStretch()
        layout.addLayout(filter_row)

        self.view = QTableView()
        self.view.setModel(self.proxy)
        self.view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.view.horizontalHeader().setStretchLastSection(True)
        for column, width in enumerate((170, 60, 200, 220, 220, 220, 70)):
            self.view.setColumnWidth(column, width)
        layout.addWidget(self.view)
        self._fill_filters()

    def set_corrections(self, corrections: Sequence[Correction]) -> None:
        """Replace the rows. A filter stays set as long as a row has its value."""
        self.model.set_corrections(corrections)
        self._fill_filters()

    def remove(self, corrections: Sequence[Correction]) -> None:
        self.model.remove(corrections)
        self._fill_filters()

    def highlighted(self) -> List[Correction]:
        """The corrections in the highlighted rows, from top to bottom."""
        rows = sorted(index.row() for index in self.view.selectionModel().selectedRows())
        return [self.correction_at(self.proxy.index(row, 0)) for row in rows]

    def correction_at(self, view_index) -> Correction:
        return self.model.corrections[self.proxy.mapToSource(view_index).row()]

    def _fill_filters(self) -> None:
        names = {
            "status": (_("All ({0})").format(len(self.model.corrections)),
                       lambda value: CorrectionStatus(value).get_translated_value()),
            "locale": (_("All locales"), str),
            "severity": (_("All severities"), _severity_text),
            "kind": (_("All kinds"), str),
        }
        order = {value: place for place, value in enumerate([*(s.value for s in CorrectionStatus), *SEVERITIES])}
        for field, combo in self.filters.items():
            all_name, name = names[field]
            counts = Counter(filter_value(correction, field) for correction in self.model.corrections)
            wanted = combo.currentData()
            combo.blockSignals(True)
            combo.clear()
            combo.addItem(all_name, None)
            for value in sorted(filter(None, counts), key=lambda value: (order.get(value, len(order)), value)):
                combo.addItem(f"{name(value)} ({counts[value]})", value)
            combo.setCurrentIndex(max(0, combo.findData(wanted) if wanted is not None else 0))
            combo.blockSignals(False)
            combo.setVisible(field == "status" or combo.count() > 2)
            self.proxy.set_filter(field, combo.currentData())


class CorrectionPreviewDialog(QDialog):
    def __init__(self, parent, corrections: Sequence[Correction], line_errors: Sequence[Tuple[int, str]] = ()):
        super().__init__(parent)
        self.setWindowTitle(_("Preview of Corrections"))
        self.resize(1200, 700)
        layout = QVBoxLayout(self)

        self.table = CorrectionTable(corrections, checkable=True)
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
        self.table.model.dataChanged.connect(self._update_apply_button)
        self._update_apply_button()

    def selected(self) -> List[Correction]:
        """The checked corrections, including those hidden by the filter."""
        return self.table.model.checked()

    def _update_apply_button(self, *_args):
        count = len(self.selected())
        self.apply_button.setText(_("Apply and save ({0})").format(count))
        self.apply_button.setEnabled(count > 0)

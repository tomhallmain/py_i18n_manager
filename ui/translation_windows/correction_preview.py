"""Table of proposed translations, and the dialog in which the user confirms them before they are applied."""

from collections import Counter
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from PyQt6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt
from PyQt6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton,
    QSplitter, QTableView, QVBoxLayout, QWidget,
)

from i18n.catalog_review_findings import SEVERITIES, severity_name
from i18n.correction_list import Correction, CorrectionStatus
from ui.app_style import AppStyle
from utils.translations import _


# Statuses that another proposed text can change.
_EDITABLE_STATUSES = frozenset({
    CorrectionStatus.APPLICABLE, CorrectionStatus.CHECK_FAILED, CorrectionStatus.CONFLICTING,
    CorrectionStatus.DONE, CorrectionStatus.NO_PROPOSAL,
})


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

    def replace(self, new_by_row: Dict[int, Correction]) -> None:
        """Replace single rows. A checked row stays checked as long as it can be."""
        for row, correction in new_by_row.items():
            self.corrections[row] = correction
            if not correction.is_selectable:
                self._checked.discard(row)
            self.dataChanged.emit(self.index(row, 0), self.index(row, self.columnCount() - 1))

    def set_checked(self, rows: Sequence[int], checked: bool) -> None:
        """Check or uncheck the rows; those that cannot be checked are left out."""
        rows = [row for row in rows if self._is_checkable(self.index(row, 0))]
        if not rows:
            return
        if checked:
            self._checked.update(rows)
        else:
            self._checked.difference_update(rows)
        self.dataChanged.emit(
            self.index(min(rows), 0), self.index(max(rows), 0), [Qt.ItemDataRole.CheckStateRole]
        )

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
        return [self.model.corrections[row] for row in self.highlighted_rows()]

    def highlighted_rows(self) -> List[int]:
        """The highlighted rows from top to bottom, as rows of the model."""
        rows = sorted(index.row() for index in self.view.selectionModel().selectedRows())
        return [self._model_row(row) for row in rows]

    def shown_rows(self) -> List[int]:
        """The rows that the filters let through, as rows of the model."""
        return [self._model_row(row) for row in range(self.proxy.rowCount())]

    def current_row(self) -> Optional[int]:
        """The row of the model with the cursor."""
        index = self.view.currentIndex()
        return self._model_row(index.row()) if index.isValid() else None

    def _model_row(self, view_row: int) -> int:
        return self.proxy.mapToSource(self.proxy.index(view_row, 0)).row()

    def replace(self, new_by_row: Dict[int, Correction]) -> None:
        """Replace single rows of the model."""
        self.model.replace(new_by_row)
        self._fill_filters()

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


def text_of(edit: QPlainTextEdit) -> str:
    """The text as entered. ``toPlainText()`` would turn non-breaking spaces into ordinary ones."""
    # Qt separates paragraphs with U+2029 and marks a line break entered with Shift+Enter as U+2028.
    return edit.document().toRawText().replace("\u2029", "\n").replace("\u2028", "\n")


class CorrectionPreviewDialog(QDialog):
    """Lets the user choose which corrections to apply. Changes nothing itself.

    ``compare`` compares rows of a correction list with the catalog, in their order; with it, the
    proposed texts can be edited.
    """

    def __init__(
        self, parent, corrections: Sequence[Correction], line_errors: Sequence[Tuple[int, str]] = (),
        title: str = "", intro: str = "",
        compare: Optional[Callable[[List[Dict[str, str]]], List[Correction]]] = None,
    ):
        super().__init__(parent)
        self._compare = compare
        # The text in the field for the proposed text before the user changes it.
        self._loaded_text = ""
        self.setWindowTitle(title or _("Preview of Corrections"))
        self.resize(1200, 800)
        layout = QVBoxLayout(self)
        if intro:
            intro_label = QLabel(intro)
            intro_label.setWordWrap(True)
            layout.addWidget(intro_label)

        splitter = QSplitter(Qt.Orientation.Vertical)
        upper = QWidget()
        upper_layout = QVBoxLayout(upper)
        upper_layout.setContentsMargins(0, 0, 0, 0)
        self.table = CorrectionTable(corrections, checkable=True)
        upper_layout.addWidget(self.table)
        upper_layout.addLayout(self._build_check_buttons())
        splitter.addWidget(upper)
        splitter.addWidget(self._build_details())
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 1)
        layout.addWidget(splitter, stretch=1)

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
        self.table.model.dataChanged.connect(self._update_buttons)
        self.table.view.selectionModel().selectionChanged.connect(self._update_buttons)
        self.table.view.selectionModel().currentChanged.connect(self._show_current)
        self.proposed_edit.textChanged.connect(self._update_buttons)
        self._show_current()

    def _button(self, text: str, slot, tooltip: str = "") -> QPushButton:
        button = QPushButton(text)
        # Enter would otherwise press it while it has the focus.
        button.setAutoDefault(False)
        button.setToolTip(tooltip)
        button.clicked.connect(lambda _checked=False: slot())
        return button

    def _build_check_buttons(self) -> QHBoxLayout:
        row = QHBoxLayout()
        self.check_shown_button = self._button(
            _("Check all shown"), lambda: self._check_shown(True),
            _("Checks the applicable rows that the filters show. Rows with a failed check are left out."),
        )
        self.uncheck_shown_button = self._button(_("Uncheck all shown"), lambda: self._check_shown(False))
        self.check_highlighted_button = self._button(
            _("Check highlighted"), lambda: self.table.model.set_checked(self.table.highlighted_rows(), True)
        )
        self.uncheck_highlighted_button = self._button(
            _("Uncheck highlighted"), lambda: self.table.model.set_checked(self.table.highlighted_rows(), False)
        )
        for button in (
            self.check_shown_button, self.uncheck_shown_button, self.check_highlighted_button,
            self.uncheck_highlighted_button,
        ):
            row.addWidget(button)
        row.addStretch()
        return row

    def _build_details(self) -> QWidget:
        """The texts of the current row in full."""
        details = QWidget()
        layout = QVBoxLayout(details)
        layout.setContentsMargins(0, 0, 0, 0)
        self.reason_label = QLabel("")
        self.reason_label.setWordWrap(True)
        self.reason_label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.reason_label)
        self.source_edit, self.current_edit, self.proposed_edit = (QPlainTextEdit() for _place in range(3))
        columns = QHBoxLayout()
        for name, edit in (
            (_("Original"), self.source_edit), (_("Text in the catalog"), self.current_edit),
            (_("Proposed"), self.proposed_edit),
        ):
            edit.setReadOnly(True)
            edit.setTabChangesFocus(True)
            column = QVBoxLayout()
            column.addWidget(QLabel(name))
            column.addWidget(edit)
            columns.addLayout(column)
        layout.addLayout(columns)
        self.use_text_button = self._button(
            _("Check and use text"), self._use_text, _("Checks the edited text and puts it into the table")
        )
        self.discard_text_button = self._button(_("Discard edit"), self._show_current)
        if self._compare:
            row = QHBoxLayout()
            row.addStretch()
            row.addWidget(self.use_text_button)
            row.addWidget(self.discard_text_button)
            layout.addLayout(row)
        else:
            for button in (self.use_text_button, self.discard_text_button):
                button.setParent(details)
                button.hide()
        return details

    def corrections(self) -> List[Correction]:
        """All corrections, with the texts that the user edited."""
        return list(self.table.model.corrections)

    def selected(self) -> List[Correction]:
        """The checked corrections, including those hidden by the filter."""
        return self.table.model.checked()

    def _check_shown(self, checked: bool) -> None:
        model = self.table.model
        rows = self.table.shown_rows()
        if checked:
            rows = [row for row in rows if model.corrections[row].status == CorrectionStatus.APPLICABLE]
        model.set_checked(rows, checked)

    def _show_current(self, *_args) -> None:
        """Fill the text fields from the current row; an edit that was not used is dropped."""
        row = self.table.current_row()
        correction = None if row is None else self.table.model.corrections[row]
        self.source_edit.setPlainText(correction.source if correction else "")
        self.current_edit.setPlainText((correction.catalog_text or "") if correction else "")
        self.proposed_edit.blockSignals(True)
        self.proposed_edit.setPlainText(correction.row["proposed"] if correction else "")
        self.proposed_edit.blockSignals(False)
        self._loaded_text = text_of(self.proposed_edit)
        self.proposed_edit.setReadOnly(
            not self._compare or correction is None or correction.status not in _EDITABLE_STATUSES
        )
        lines = [f"{correction.row['locale']}: {correction.key}", correction.reason()] if correction else [
            _("Click a row to see its texts in full.")
        ]
        if correction and correction.row.get("note"):
            lines.append(correction.row["note"])
        self.reason_label.setText("\n".join(lines))
        self._update_buttons()

    def _has_open_edit(self) -> bool:
        return not self.proposed_edit.isReadOnly() and text_of(self.proposed_edit) != self._loaded_text

    def _use_text(self) -> None:
        """Put the edited text into its row, and compare the rows for the same translation again."""
        row = self.table.current_row()
        if row is None or not self._has_open_edit():
            return
        model = self.table.model
        edited = model.corrections[row]
        # Two proposals for one translation conflict, so an edit can change the status of other rows.
        related = [
            place for place, correction in enumerate(model.corrections)
            if correction.key == edited.key and correction.row["locale"] == edited.row["locale"]
        ]
        new_row = {**edited.row, "proposed": text_of(self.proposed_edit)}
        compared = dict(zip(related, self._compare(
            [new_row if place == row else model.corrections[place].row for place in related]
        )))
        model.set_checked([row], False)
        self.table.replace(compared)
        if compared[row].status == CorrectionStatus.APPLICABLE:
            model.set_checked([row], True)
        self._show_current()

    def _update_buttons(self, *_args) -> None:
        # With an open edit, another row or the filters would drop it, and applying would ignore it.
        editing = self._has_open_edit()
        self.table.setEnabled(not editing)
        self.use_text_button.setEnabled(editing)
        self.discard_text_button.setEnabled(editing)
        for button in (self.check_shown_button, self.uncheck_shown_button):
            button.setEnabled(not editing)
        highlighted = any(correction.is_selectable for correction in self.table.highlighted())
        for button in (self.check_highlighted_button, self.uncheck_highlighted_button):
            button.setEnabled(not editing and highlighted)
        count = len(self.selected())
        self.apply_button.setText(_("Apply and save ({0})").format(count))
        self.apply_button.setEnabled(count > 0 and not editing)

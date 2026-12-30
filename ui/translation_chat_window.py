"""Chat about the translations of the recent projects, with a table of the last comparison."""

import html
from dataclasses import dataclass, replace
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Sequence, Tuple

from PyQt6.QtCore import QAbstractTableModel, QModelIndex, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QAbstractItemView, QApplication, QDialog, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QPushButton,
    QSplitter, QTableView, QTextEdit, QVBoxLayout, QWidget,
)

from i18n.chat_changes import ProposedChanges
from i18n.correction_list import Correction, compare_rows
from i18n.llm_catalog_review import create_checker
from i18n.project_comparison import (
    Comparison, ComparisonRow, ComparisonStatus, ProjectCatalogs, ProjectReadError, copy_catalog, read_catalog,
)
from i18n.translation_chat import TranslationChat
from i18n.translation_manager_results import TranslationAction
from lib.llm import LLMGenerationCancelled
from lib.multi_display import SmartWindow
from ui.app_style import AppStyle
from ui.plural_loss_prompt import confirm_plural_loss
from ui.translation_windows.correction_preview import CorrectionPreviewDialog, text_of
from utils.globals import ProjectType
from utils.llm_config import STATE_CHAT, ConfiguredLLM
from utils.logging_setup import get_logger
from utils.translations import _

logger = get_logger("translation_chat_window")


@dataclass(frozen=True)
class OpenProject:
    """The project open in the main window. ``manager`` is None until its catalog is loaded."""

    path: Optional[str] = None
    manager: Any = None
    # Whether another thread is reading or writing the catalog, which can be incomplete then.
    is_busy: bool = False


@dataclass(frozen=True)
class UnsavedEdits:
    """Edits in the editor windows of the main window."""

    # Key and locale of translations that must not be overwritten.
    translations: FrozenSet[tuple] = frozenset()
    # Whether a window has edits that any write to the project would lose.
    must_be_saved_first: bool = False


class ChatWorker(QThread):
    """Answers one question."""

    progress = pyqtSignal(str)
    answered = pyqtSignal(object)  # ChatAnswer
    failed = pyqtSignal(str)
    cancelled = pyqtSignal()

    def __init__(self, chat: TranslationChat, llm, question: str, current_project: Optional[str],
                 proposals: Sequence[Dict[str, str]], checker=None):
        super().__init__()
        self._chat = chat
        self._llm = llm
        self._question = question
        self._current_project = current_project
        self._proposals = proposals
        self._checker = checker
        self._cancel = False

    def cancel(self) -> None:
        self._cancel = True
        self._llm.cancel_generation()

    def run(self) -> None:
        try:
            answer = self._chat.ask(
                self._llm, self._question, self._current_project, self._proposals,
                on_progress=self.progress.emit, should_cancel=lambda: self._cancel,
                checker=self._checker,
            )
        except LLMGenerationCancelled:
            self.cancelled.emit()
        except Exception as e:
            logger.error(_("The question could not be answered: {0}").format(e), exc_info=True)
            self.failed.emit(str(e))
        else:
            self.answered.emit(answer)


class ComparisonModel(QAbstractTableModel):
    """The rows of a comparison, those that can be applied first."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows: List[ComparisonRow] = []
        self._headers = [
            _("Project"), _("Locale"), _("Status"), _("Original"), _("Text in the project"), _("Text to compare with"),
        ]

    def set_rows(self, rows: Sequence[ComparisonRow]) -> None:
        self.beginResetModel()
        self.rows = sorted(rows, key=lambda row: not row.is_applicable)
        self.endResetModel()

    def mark_applied(self, applied: Dict[tuple, str]) -> None:
        """Show the new texts, given by (path, key, locale). The user can have edited them."""
        for place, row in enumerate(self.rows):
            text = applied.get((row.path, row.key, row.locale))
            if text is not None:
                status = ComparisonStatus.SAME if text == row.wanted else ComparisonStatus.DIFFERENT
                self.rows[place] = replace(row, status=status, current=text)
        if self.rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.rows) - 1, len(self._headers) - 1))

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._headers)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self._headers[section]
        return super().headerData(section, orientation, role)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or role not in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return None
        row = self.rows[index.row()]
        status = row.status.get_translated_value()
        if not row.same_context:
            status = _("{0}, other context").format(status)
        return (row.project, row.locale, status, row.source, row.current, row.wanted)[index.column()]


class QuestionEdit(QPlainTextEdit):
    """A field for several lines. Enter submits them; with Shift it starts a new line."""

    submitted = pyqtSignal()

    def keyPressEvent(self, event) -> None:
        is_enter = event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
        if is_enter and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            event.accept()
            # A key held down must not send again.
            if not event.isAutoRepeat():
                self.submitted.emit()
            return
        super().keyPressEvent(event)


class TranslationChatWindow(SmartWindow):
    """Questions about all recent projects.

    ``open_project`` returns the project open in the main window, and ``open_proposals`` the open
    proposals of its last LLM review. Changes to that project go through ``translation_updated``,
    so that its catalog in memory stays up to date; the files of other projects are written here.

    Changes that the model proposes are kept until the user has decided about them in the preview,
    the model proposes others, or another catalog is open.
    """

    translation_updated = pyqtSignal(str, list)  # locale, [(key, new_value), ...]

    def __init__(self, parent, settings_manager, open_project: Callable[[], OpenProject],
                 open_proposals: Callable[[], List[Dict[str, str]]] = list,
                 unsaved_edits: Callable[[], UnsavedEdits] = UnsavedEdits):
        super().__init__(persistent_parent=parent, title=_("Translation Chat"), geometry="1000x700",
                         offset_x=50, offset_y=50)
        self._settings_manager = settings_manager
        self._open_project = open_project
        self._open_proposals = open_proposals
        self._unsaved_edits = unsaved_edits
        self._changes: Optional[ProposedChanges] = None
        self._catalogs = ProjectCatalogs(settings_manager, [])
        self._chat = TranslationChat(self._catalogs)
        self._worker: Optional[ChatWorker] = None
        # Whether the preview is to open once the worker has ended.
        self._review_wanted = False
        self._setup_ui()
        self._update_controls()
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self._on_app_about_to_quit)

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        intro = QLabel(_(
            "Ask about the translations of your recent projects. The texts needed for an answer go to the server "
            "from LLM Settings, also those of projects that are not open. The model can be wrong; the table shows "
            "what the program found in the files. The model can propose changes to the open project. Nothing is "
            "changed until you confirm it."
        ))
        intro.setWordWrap(True)
        layout.addWidget(intro)

        splitter = QSplitter(Qt.Orientation.Vertical)
        self._transcript = QTextEdit()
        self._transcript.setReadOnly(True)
        splitter.addWidget(self._transcript)

        result = QWidget()
        result_layout = QVBoxLayout(result)
        result_layout.setContentsMargins(0, 0, 0, 0)
        self._result_label = QLabel(_("No comparison yet."))
        self._result_label.setWordWrap(True)
        result_layout.addWidget(self._result_label)
        self._model = ComparisonModel(self)
        self._table = QTableView()
        self._table.setModel(self._model)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self._table.horizontalHeader().setStretchLastSection(True)
        for column, width in enumerate((150, 60, 170, 200, 200)):
            self._table.setColumnWidth(column, width)
        self._table.selectionModel().selectionChanged.connect(self._update_controls)
        result_layout.addWidget(self._table)
        self._apply_btn = QPushButton(_("Apply highlighted…"))
        self._apply_btn.setStyleSheet(AppStyle.get_write_action_button_css())
        self._apply_btn.setToolTip(_("Shows a preview for each project before its files are written"))
        self._apply_btn.clicked.connect(self._on_apply)
        apply_row = QHBoxLayout()
        apply_row.addWidget(self._apply_btn)
        apply_row.addStretch()
        result_layout.addLayout(apply_row)
        splitter.addWidget(result)

        self._status = QLabel("")
        question_area = QWidget()
        question_layout = QVBoxLayout(question_area)
        question_layout.setContentsMargins(0, 0, 0, 0)
        status_row = QHBoxLayout()
        status_row.addWidget(self._status, stretch=1)
        question_layout.addLayout(status_row)
        input_row = QHBoxLayout()
        self._input = QuestionEdit()
        self._input.setTabChangesFocus(True)
        self._input.setMinimumHeight(4 * self._input.fontMetrics().lineSpacing())
        self._input.setToolTip(_("Enter sends the question, Shift+Enter starts a new line"))
        self._input.setPlaceholderText(_(
            "For example: I changed the translation of \"Save\" in project X. Which projects do not have it yet?"
        ))
        self._input.submitted.connect(self._on_send)
        self._send_btn = QPushButton(_("Send"))
        self._send_btn.clicked.connect(self._on_send)
        self._cancel_btn = QPushButton(_("Cancel"))
        self._cancel_btn.clicked.connect(self._on_cancel)
        self._new_btn = QPushButton(_("New conversation"))
        self._new_btn.clicked.connect(self._on_new_conversation)
        self._review_btn = QPushButton("")
        self._review_btn.clicked.connect(self._review_changes)
        status_row.addWidget(self._review_btn)
        input_row.addWidget(self._input, stretch=1)
        buttons = QVBoxLayout()
        for button in (self._send_btn, self._cancel_btn, self._new_btn):
            buttons.addWidget(button)
        buttons.addStretch()
        input_row.addLayout(buttons)
        question_layout.addLayout(input_row)
        splitter.addWidget(question_area)
        # The question can be given more room, but not be hidden.
        splitter.setCollapsible(2, False)
        for place, stretch in enumerate((1, 1, 0)):
            splitter.setStretchFactor(place, stretch)
        layout.addWidget(splitter, stretch=1)

    def _update_controls(self, *_args) -> None:
        running = self._worker is not None
        self._send_btn.setEnabled(not running)
        self._new_btn.setEnabled(not running)
        self._cancel_btn.setEnabled(running)
        self._review_btn.setVisible(self._changes is not None)
        self._review_btn.setEnabled(not running)
        self._review_btn.setText(
            _("Review proposed changes ({0})…").format(len(self._changes.rows) if self._changes else 0)
        )
        self._apply_btn.setEnabled(not running and any(row.is_applicable for row in self._highlighted()))

    def _add_to_transcript(self, speaker: str, text: str) -> None:
        body = html.escape(text).replace("\n", "<br>")
        self._transcript.append(f"<b>{html.escape(speaker)}</b><br>{body}<br>")

    def _on_send(self) -> None:
        question = text_of(self._input).strip()
        if not question or self._worker is not None:
            return
        self._catalogs.set_paths(self._settings_manager.load_recent_projects())
        project = self._open_project()
        if project.is_busy:
            self._status.setText(_("The open project is being processed. Send the question again after that."))
            return
        path = project.path
        # Copied here, since the catalog is only changed in this thread.
        self._catalogs.set_open(copy_catalog(path, project.manager) if project.manager else None)
        checker = None
        if project.manager:
            checker = create_checker(
                project.manager.translations, project.manager.default_locale, self._settings_manager, path
            )
        if self._changes:
            self._chat.report_changes([
                (row, "not confirmed yet; new changes replace it") for row in self._changes.rows
            ])
        llm = ConfiguredLLM(self._settings_manager.get_llm_model_multi_locale(path), STATE_CHAT)
        self._input.clear()
        self._add_to_transcript(_("You"), question)
        worker = ChatWorker(self._chat, llm, question, path, self._open_proposals(), checker)
        worker.progress.connect(self._status.setText)
        worker.answered.connect(self._on_answered)
        worker.failed.connect(self._on_failed)
        worker.cancelled.connect(self._on_cancelled)
        # Emitted last, once the thread no longer runs: only then may the reference go.
        worker.finished.connect(self._on_worker_finished)
        self._worker = worker
        self._update_controls()
        worker.start()

    def _on_answered(self, answer) -> None:
        self._add_to_transcript(_("Answer"), answer.text)
        if answer.comparison:
            self._show_comparison(answer.comparison)
        if answer.changes:
            self._changes = answer.changes
            self._review_wanted = True

    def _on_failed(self, message: str) -> None:
        self._add_to_transcript(_("Error"), message)

    def _on_cancelled(self) -> None:
        self._add_to_transcript(_("Cancelled."), "")

    def _on_worker_finished(self) -> None:
        worker, self._worker = self._worker, None
        if worker is not None:
            worker.wait()
            worker.deleteLater()
        self._catalogs.set_open(None)
        self._status.clear()
        self._update_controls()
        if self._review_wanted:
            self._review_wanted = False
            # Not from here: the dialog runs its own event loop, in which the worker is deleted.
            QTimer.singleShot(0, self._open_review)

    def _on_cancel(self) -> None:
        if self._worker is not None:
            self._worker.cancel()
            self._status.setText(_("Cancelling…"))

    def _on_new_conversation(self) -> None:
        self._chat = TranslationChat(self._catalogs)
        self._changes = None
        self._transcript.clear()
        self._model.set_rows([])
        self._result_label.setText(_("No comparison yet."))
        self._update_controls()

    def _show_comparison(self, comparison: Comparison) -> None:
        self._model.set_rows(comparison.rows)
        lines = [_("Compared with {0}: {1} projects, {2} texts that differ or are missing").format(
            comparison.reference_name, len(comparison.compared), sum(row.is_applicable for row in comparison.rows)
        )]
        lines += [_("Not read: {0} ({1})").format(name, reason) for name, reason in comparison.errors.items()]
        lines += [
            _("Not compared in {0}: {1}").format(name, ", ".join(f"{domain}.pot" for domain in domains))
            for name, domains in comparison.unused_pot_files.items()
        ]
        self._result_label.setText("\n".join(lines))
        self._update_controls()

    def _highlighted(self) -> List[ComparisonRow]:
        places = sorted(index.row() for index in self._table.selectionModel().selectedRows())
        return [self._model.rows[place] for place in places]

    def _on_apply(self) -> None:
        by_path: Dict[str, List[ComparisonRow]] = {}
        for row in self._highlighted():
            if row.is_applicable:
                by_path.setdefault(row.path, []).append(row)
        for path, rows in by_path.items():
            try:
                self._apply_to_project(path, rows)
            except (ProjectReadError, OSError) as e:
                logger.error(_("Could not apply translations to {0}: {1}").format(path, e))
                QMessageBox.warning(
                    self, _("Error"), _("Could not apply translations to {0}: {1}").format(rows[0].project, e)
                )
        self._update_controls()

    def _open_review(self) -> None:
        """Open the preview unasked, unless that would disturb: the button stays in any case."""
        if self.isVisible() and QApplication.activeModalWidget() is None:
            self._review_changes()

    def _review_changes(self) -> None:
        """Let the user decide about the changes that the model proposed, and enter the confirmed ones."""
        changes = self._changes
        if changes is None or self._worker is not None:
            return
        project = self._open_project()
        if project.path != changes.path or (
            project.manager and project.manager.get_pot_domain() != changes.pot_domain
        ):
            self._changes = None
            self._chat.report_changes([
                (row, "not applied, another project or POT file was opened") for row in changes.rows
            ])
            self._add_to_transcript(_("Proposed changes"), _(
                "The proposed changes were dropped, because another project or POT file is open now."
            ))
            self._update_controls()
            return
        if project.manager is None or project.is_busy:
            self._status.setText(_("The project is not loaded yet or is being processed."))
            return
        # Before the preview, so that no decisions made there are lost.
        if self._unsaved_edits().must_be_saved_first:
            self._status.setText(self._unsaved_items_text())
            return
        name = self._catalogs.name_of(changes.path) or changes.path
        corrections, selected = self._confirm(
            project.manager, changes.path, changes.rows, _("Proposed changes") + f" - {name}",
            _("The model proposes these changes to the project {0}. Only checked rows are applied.").format(name),
        )
        if not selected:
            return
        try:
            refused = self._enter_into_open_project(changes.path, changes.pot_domain, selected)
        except ProjectReadError as e:
            # With the texts that the user edited, for the next attempt.
            self._changes = replace(changes, rows=[correction.row for correction in corrections])
            QMessageBox.warning(self, _("Error"), str(e))
            return
        self._changes = None
        self._report_decisions(changes.rows, corrections, selected, refused)
        self._update_controls()

    @staticmethod
    def _unsaved_items_text() -> str:
        return _("The Outstanding Items window has unsaved changes or a running translation. Finish or close it first.")

    def _report_decisions(self, rows, corrections, selected, refused) -> None:
        """Say in the chat, and to the model with the next question, what became of each change."""
        chosen = {id(correction) for correction in selected}
        refused_targets = {(correction.key, correction.row["locale"]) for correction, _reason in refused}
        results = []
        for row, correction in zip(rows, corrections):
            if id(correction) not in chosen:
                result = "discarded by the user"
            elif (correction.key, row["locale"]) in refused_targets:
                result = "not applied, the text had changed or is being edited"
            elif correction.row["proposed"] != row["proposed"]:
                result = "applied with a text edited by the user"
            else:
                result = "applied"
            results.append((correction.row, result))
        self._chat.report_changes(results)
        applied = len(selected) - len(refused)
        lines = [_("Applied: {0}").format(applied), _("Discarded: {0}").format(len(corrections) - len(selected))]
        lines += [
            _("Not applied: {0} ({1}): {2}").format(correction.key, correction.row["locale"], reason)
            for correction, reason in refused
        ]
        self._add_to_transcript(_("Proposed changes"), "\n".join(lines))

    def _confirm(
        self, manager, path: str, rows: Sequence[Dict[str, str]], title: str, intro: str
    ) -> Tuple[List[Correction], List[Correction]]:
        """Show the preview; returns all corrections, with edits, and the confirmed ones."""
        def compare(rows):
            return self._compare(manager, path, rows)

        dialog = CorrectionPreviewDialog(self, compare(rows), title=title, intro=intro, compare=compare)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        corrections, selected = dialog.corrections(), dialog.selected() if accepted else []
        dialog.deleteLater()
        return corrections, selected

    def _compare(self, manager, path: str, rows: Sequence[Dict[str, str]]) -> List[Correction]:
        checker = create_checker(manager.translations, manager.default_locale, self._settings_manager, path)
        return compare_rows(rows, manager.translations, manager.locales, checker)

    def _apply_to_project(self, path: str, rows: Sequence[ComparisonRow]) -> None:
        """Show what the rows would change now, and enter what the user leaves checked."""
        project = self._open_project()
        is_open = path == project.path
        if is_open and (project.manager is None or project.is_busy):
            raise ProjectReadError(_("The project is not loaded yet or is being processed."))
        if is_open and self._unsaved_edits().must_be_saved_first:
            raise ProjectReadError(self._unsaved_items_text())
        manager = project.manager if is_open else read_catalog(path, self._settings_manager).manager
        _corrections, selected = self._confirm(manager, path, [{
            "locale": row.locale, "msgctxt": row.key.context, "msgid": row.key.msgid, "source": row.source,
            "current": row.current, "proposed": row.wanted, "severity": "",
            "note": "" if row.same_context else _("The message has another context in this project"),
        } for row in rows], _("Preview of Corrections") + f" - {rows[0].project}",
            _("Translations for the project {0}. Only checked rows are applied.").format(rows[0].project))
        if not selected:
            return
        if is_open:
            refused = self._enter_into_open_project(path, manager.get_pot_domain(), selected)
            if refused:
                QMessageBox.information(self, _("Preview of Corrections"), "\n".join(
                    _("Not applied: {0} ({1}): {2}").format(correction.key, correction.row["locale"], reason)
                    for correction, reason in refused
                ))
            refused_ids = {id(correction) for correction, _reason in refused}
            selected = [correction for correction in selected if id(correction) not in refused_ids]
        elif not self._write(manager, selected, rows[0].project):
            return
        self._model.mark_applied({
            (path, correction.key, correction.row["locale"]): correction.row["proposed"]
            for correction in selected
        })

    def _enter_into_open_project(
        self, path: str, pot_domain: Optional[str], corrections: Sequence[Correction]
    ) -> List[Tuple[Correction, str]]:
        """Enter confirmed corrections; returns those left out, with the reason.

        Compared again, since the catalog can have changed while the preview was open. Raises
        ProjectReadError if nothing can be entered now.
        """
        project = self._open_project()
        if project.path != path or project.manager is None or project.is_busy or (
            project.manager.get_pot_domain() != pot_domain
        ):
            raise ProjectReadError(_("The project is not loaded yet or is being processed."))
        edits = self._unsaved_edits()
        if edits.must_be_saved_first:
            raise ProjectReadError(self._unsaved_items_text())
        compared = self._compare(project.manager, path, [correction.row for correction in corrections])
        refused, changes = [], {}
        for correction, now in zip(corrections, compared):
            if (correction.key, correction.row["locale"]) in edits.translations:
                refused.append((correction, _("The translation is being edited in the All Translations window")))
                continue
            if not now.is_selectable:
                refused.append((correction, now.reason()))
                continue
            changes.setdefault(correction.row["locale"], []).append((correction.key, correction.row["proposed"]))
        for locale, locale_changes in changes.items():
            self.translation_updated.emit(locale, locale_changes)
        return refused

    def _write(self, manager, corrections: Sequence[Correction], project: str) -> bool:
        """Write the corrections to the files of a project that is not open; returns whether it worked."""
        locales = {correction.row["locale"] for correction in corrections}
        plural_files = manager.find_plural_entries(locales)
        if plural_files:
            if not confirm_plural_loss(self, plural_files):
                return False
            manager.set_plural_loss_allowed(True)
        for correction in corrections:
            manager.translations[correction.key].add_translation(
                correction.row["locale"], correction.row["proposed"]
            )
        results = manager.manage_translations(TranslationAction.WRITE_PO_FILES, locales)
        if not results.action_successful:
            message = results.error_message or _("The translations could not be written.")
            logger.error(_("Could not apply translations to {0}: {1}").format(project, message))
            QMessageBox.warning(self, _("Error"), message)
            return False
        logger.info(_("Applied {0} translations to {1}").format(len(corrections), project))
        text = _("Applied {0} translations to {1}").format(len(corrections), project)
        if manager._project_type == ProjectType.PYTHON:
            text += "\n\n" + _("The MO files are not updated. Open the project and use Compile Translations for that.")
        QMessageBox.information(self, _("Success"), text)
        return True

    def _on_app_about_to_quit(self) -> None:
        """Destroying a thread that still runs would abort the process."""
        worker = self._worker
        if worker is None or not worker.isRunning():
            return
        worker.cancel()
        if not worker.wait(5000):
            logger.warning("Chat thread did not stop before app exit; terminating it.")
            worker.terminate()
            worker.wait()

    def closeEvent(self, event) -> None:
        self._on_cancel()
        super().closeEvent(event)

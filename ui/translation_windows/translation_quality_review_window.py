"""
Translation quality review (single entry point for two related feature areas):

1. **Possible issues** — lower-severity signals (built-in heuristics and the project's rules file,
   via ``QUALITY_REVIEW``).

2. **Business rules** — runs only the ``[[rules]]`` of the rules file, and keeps notes about rules
   that no pattern can check in the settings.

3. **LLM-assisted review** — batched catalog review in :mod:`i18n.llm_catalog_review`; its proposals
   are shown in a table, to be applied or rejected.

The heuristic tab reuses
:func:`ui.translation_windows.base_translation_window.create_frozen_translation_table`.
"""

from __future__ import annotations

import json
import os
import re
from typing import TYPE_CHECKING, Any, Optional, Sequence, Set

from PyQt6.QtCore import QObject, Qt, QThread, pyqtSignal
from PyQt6.QtGui import QAction, QStandardItem
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QInputDialog,
    QPushButton,
    QSplitter,
    QTabWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from i18n.invalid_translation_groups import TranslationQualityFindings
from i18n.catalog_review_findings import KINDS, SEVERITIES, SUMMARY_SYSTEM_PROMPT
from i18n.correction_list import CorrectionStatus, compare_rows
from i18n.llm_catalog_review import CatalogLlmReviewResult, create_checker
from i18n.translation_group import TranslationKey
from i18n.translation_manager_results import TranslationAction, TranslationManagerResults
from ui.translation_windows.base_translation_window import (
    BaseTranslationWindow,
    create_frozen_translation_table,
    create_source_excerpts,
)
from ui.app_style import AppStyle
from ui.translation_windows.correction_list_import import save_rows
from ui.translation_windows.correction_preview import CorrectionTable
from ui.llm_settings_dialog import LLMSettingsDialog
from ui.quality_review_exclusions_dialog import QualityReviewExclusionsDialog
from utils.logging_setup import get_logger
from utils.translations import _
from utils.utils import Utils
from workers.translation_worker import TranslationWorker

if TYPE_CHECKING:
    from i18n.i18n_manager import I18NManager

logger = get_logger("translation_quality_review_window")


class _FakeInstantLlm:
    """Stand-in for :class:`utils.llm_config.ConfiguredLLM` used by the "Simulate" button (see
    :meth:`TranslationQualityReviewWindow._on_run_simulated_llm_analysis`).

    Answers every ``generate_text`` call immediately with sample findings for the first entries
    of the batch: their translation with a check mark added. So a
    simulated run drives the same worker/QThread lifecycle as a real one -- the same
    ``finished``/``progress`` signals and one round trip per batch through
    :func:`i18n.llm_catalog_review.run_catalog_llm_review` -- with no network I/O and no LLM
    credits spent. Exists to let that lifecycle (see ``_launch_llm_worker`` /
    ``_cleanup_llm_thread``) be re-verified quickly and repeatedly after touching it, instead of
    paying for a real multi-minute catalog review just to reach the same code path.
    """

    _FINDINGS_PER_BATCH = 5

    def generate_text(self, prompt, *, system_prompt=None, timeout=None, priority=None):
        if system_prompt == SUMMARY_SYSTEM_PROMPT:
            return "[simulated summary]"
        findings, entry_id = [], None
        for line in prompt.split("\n"):
            entry = re.fullmatch(r"\[(e[0-9]+)\]", line)
            text = re.fullmatch(r'(\S+): (".*")', line)
            if entry:
                entry_id = entry[1]
            elif text and entry_id and len(findings) < self._FINDINGS_PER_BATCH:
                current = json.loads(text[2])
                findings.append({
                    "id": entry_id,
                    "locale": text[1],
                    "kind": list(KINDS)[len(findings) % len(KINDS)],
                    "severity": SEVERITIES[len(findings) % len(SEVERITIES)],
                    "current": current,
                    "proposed": current.strip() + " \u2713",
                    "reason": "Simulated.",
                })
        return json.dumps({"findings": findings})


class _CatalogLlmWorker(QObject):
    """Runs :func:`i18n.llm_catalog_review.run_catalog_llm_review` off the UI thread."""

    progress = pyqtSignal(str)
    finished = pyqtSignal(object)

    def __init__(
        self,
        translations,
        locales: list,
        default_locale: str,
        settings_manager,
        project_path: str,
        llm_override: Optional[object] = None,
        translation_files: Sequence[str] = (),
    ):
        super().__init__()
        self._translations = translations
        self._locales = locales
        self._default_locale = default_locale
        self._settings_manager = settings_manager
        self._project_path = project_path
        self._llm_override = llm_override
        self._translation_files = translation_files
        self._cancel = False

    def cancel(self) -> None:
        self._cancel = True

    def run(self) -> None:
        from i18n.llm_catalog_review import run_catalog_llm_review

        excerpts = None
        if self._llm_override is not None:
            llm = self._llm_override
        else:
            from utils.llm_config import STATE_CATALOG_REVIEW, ConfiguredLLM
            from utils.settings_manager import SettingsManager

            if self._settings_manager:
                model_name = self._settings_manager.get_llm_model_multi_locale(self._project_path)
            else:
                model_name = SettingsManager.DEFAULT_LLM_MODEL_MULTI_LOCALE
            llm = ConfiguredLLM(model_name, STATE_CATALOG_REVIEW)
            excerpts = create_source_excerpts(self._settings_manager, self._project_path, llm)
        try:
            result = run_catalog_llm_review(
                llm,
                self._translations,
                self._locales,
                self._default_locale,
                self._settings_manager,
                self._project_path,
                on_progress=lambda m: self.progress.emit(m),
                should_cancel=lambda: self._cancel,
                log_responses=self._llm_override is None,
                excerpts=excerpts,
                translation_files=self._translation_files,
            )
        except Exception as e:
            result = CatalogLlmReviewResult(error_message=str(e))
        self.finished.emit(result)


class TranslationQualityReviewWindow(BaseTranslationWindow):
    """Advisory translation checks, custom rules, and optional LLM catalog review."""

    #: Request main window to open
    #: :class:`~ui.translation_windows.all_translations_window.AllTranslationsWindow`
    #: and scroll to this key; second argument is locale code or ``None``.
    navigate_to_all_translations_requested = pyqtSignal(object, object)
    translation_updated = pyqtSignal(str, list)  # locale, [(key, new_value), ...]

    def __init__(
        self,
        parent=None,
        project_path: Optional[str] = None,
        settings_manager=None,
        i18n_manager: Optional["I18NManager"] = None,
    ):
        super().__init__(
            parent=parent,
            title=_("Translation Quality Review"),
            geometry="1080x620",
            offset_x=40,
            offset_y=40,
        )
        self.project_path = project_path
        self.settings_manager = settings_manager
        self._i18n_manager = i18n_manager
        self._excluded_msgids: Set[str] = set()
        self._latin_ignore_patterns: Set[str] = set()
        self._custom_rules: list[dict[str, Any]] = []
        self._heuristic_rows: list[dict[str, Any]] = []
        self._heuristic_worker: Optional[TranslationWorker] = None
        self._llm_thread: Optional[QThread] = None
        self._llm_worker: Optional[_CatalogLlmWorker] = None
        # Rows of a correction list for the proposals of the last review, without the rejected ones.
        self._proposals: list[dict[str, str]] = []
        # The catalog of a simulated review, whose proposals cannot be applied; else None.
        self._simulated: Optional[tuple] = None
        # Whether the running review belongs to the project that is still shown.
        self._llm_result_wanted = False

        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self._on_app_about_to_quit)

        self._setup_ui()
        self._refresh_lists_from_settings()
        self._update_settings_dependent_controls()

    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)

        intro = QLabel(
            _(
                "Review possible issues (lower severity than Outstanding Items), manage "
                "exclusions and business rules per project, and use the LLM tab when "
                "catalog review is enabled. Findings may be false positives—verify before changing translations."
            )
        )
        intro.setWordWrap(True)
        intro.setObjectName("translationQualityIntro")
        root.addWidget(intro)

        splitter = QSplitter(Qt.Orientation.Vertical)
        root.addWidget(splitter, stretch=1)

        self._tabs = QTabWidget()
        splitter.addWidget(self._tabs)

        self._tabs.addTab(self._build_heuristic_tab(), _("Possible issues"))
        self._tabs.addTab(self._build_rules_tab(), _("Business rules"))
        self._tabs.addTab(self._build_llm_tab(), _("LLM review"))

    def _build_heuristic_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)

        heuristic_intro = QLabel(
            _(
                "Built-in checks: non-Latin-script locales with Latin words/runs and a separate mixed-script Latin-leakage signal; translations identical "
                "to the default locale or to other non-default locales; advisory check for trailing sentence-stop mismatches vs. the default "
                "(extra, missing, or wrong stop for the locale); quote-character style mismatches vs. the locale's expected style "
                "(project setting, else a built-in per-language default, else the locale's own dominant style in the catalog). "
                "Each finding is one row per key, with all affected locales listed in Locales. "
                "Respects project exclusions and ignore patterns. (English-ratio heuristic reserved.)"
            )
        )
        heuristic_intro.setWordWrap(True)
        layout.addWidget(heuristic_intro)
        filter_box = QGroupBox(_("Filters"))
        filter_layout = QGridLayout(filter_box)
        filter_layout.addWidget(QLabel(_("Key contains:")), 0, 0)
        self._filter_key_edit = QLineEdit()
        self._filter_key_edit.setPlaceholderText(_("e.g. home.index"))
        self._filter_key_edit.textChanged.connect(self._apply_heuristic_filters)
        filter_layout.addWidget(self._filter_key_edit, 0, 1)

        filter_layout.addWidget(QLabel(_("Default value contains:")), 0, 2)
        self._filter_default_edit = QLineEdit()
        self._filter_default_edit.textChanged.connect(self._apply_heuristic_filters)
        filter_layout.addWidget(self._filter_default_edit, 0, 3)

        filter_layout.addWidget(QLabel(_("Locale value contains:")), 1, 0)
        self._filter_locale_value_edit = QLineEdit()
        self._filter_locale_value_edit.textChanged.connect(self._apply_heuristic_filters)
        filter_layout.addWidget(self._filter_locale_value_edit, 1, 1)

        filter_layout.addWidget(QLabel(_("Detail contains:")), 1, 2)
        self._filter_detail_edit = QLineEdit()
        self._filter_detail_edit.textChanged.connect(self._apply_heuristic_filters)
        filter_layout.addWidget(self._filter_detail_edit, 1, 3)

        filter_layout.addWidget(QLabel(_("Target locale:")), 2, 0)
        self._filter_locale_combo = self._create_multi_select_combo(_("All locales"))
        filter_layout.addWidget(self._filter_locale_combo, 2, 1)

        filter_layout.addWidget(QLabel(_("Signal:")), 2, 2)
        self._filter_signal_combo = self._create_multi_select_combo(_("All signals"))
        filter_layout.addWidget(self._filter_signal_combo, 2, 3)
        layout.addWidget(filter_box)

        self._heuristic_table = create_frozen_translation_table()
        self._heuristic_table.setColumnCount(6)
        self._heuristic_table.setHorizontalHeaderLabels(
            [
                _("Key"),
                _("Locales"),
                _("Default locale value"),
                _("Locale value"),
                _("Signal"),
                _("Detail"),
            ]
        )
        hdr = self._heuristic_table.horizontalHeader()
        # Avoid Stretch on column 0: it would consume ~all width after tiny Signal cells,
        # hiding Detail. Key is Interactive (user-resizable); Detail stretches for readability.
        # All findings are group-scoped (see _grouped_locale_finding), so there is no separate
        # single-locale column — affected locales are always listed in "Locales".
        # Signal is fixed-width Interactive rather than ResizeToContents: ResizeToContents
        # recomputes from whatever rows are currently in the model, so filtering to a narrower
        # set of signal names changed this column's width on every re-render and reflowed the
        # Stretch "Detail" column after it (looked like columns "shifting" when filtering).
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionsClickable(True)
        hdr.setSortIndicatorShown(True)
        self._heuristic_table.setColumnWidth(0, 190)
        self._heuristic_table.setColumnWidth(1, 130)
        self._heuristic_table.setColumnWidth(2, 170)
        self._heuristic_table.setColumnWidth(3, 170)
        self._heuristic_table.setColumnWidth(4, 210)
        self._heuristic_table.setSortingEnabled(True)
        self._heuristic_table.cellDoubleClicked.connect(self._on_heuristic_cell_double_clicked)
        self._heuristic_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._heuristic_table.customContextMenuRequested.connect(self._on_heuristic_context_menu)
        if hasattr(self._heuristic_table, "_frozen_table"):
            frozen = self._heuristic_table._frozen_table
            frozen.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            frozen.customContextMenuRequested.connect(self._on_heuristic_frozen_context_menu)
        layout.addWidget(self._heuristic_table, stretch=1)

        row = QHBoxLayout()
        self._run_heuristic_btn = QPushButton(_("Run heuristic analysis"))
        self._run_heuristic_btn.setToolTip(
            _("Reloads from disk and scans for advisory signals (may take a moment).")
        )
        self._run_heuristic_btn.clicked.connect(self._on_run_heuristic_analysis)
        row.addWidget(self._run_heuristic_btn)
        self._unicode_help_btn = QPushButton(_("IDE glyph highlight help"))
        self._unicode_help_btn.setToolTip(
            _("Explain why IDE character highlighting can differ from script heuristics.")
        )
        self._unicode_help_btn.clicked.connect(self._on_unicode_highlight_help)
        row.addWidget(self._unicode_help_btn)
        self._export_filtered_btn = QPushButton(_("Export filtered TSV…"))
        self._export_filtered_btn.setToolTip(
            _("Export the currently filtered rows from this table to a TSV file.")
        )
        self._export_filtered_btn.clicked.connect(self._on_export_filtered_tsv)
        row.addWidget(self._export_filtered_btn)
        self._manage_exclusions_btn = QPushButton(_("Heuristic exclusions..."))
        self._manage_exclusions_btn.setToolTip(
            _("Manage excluded msgids and ignore regex patterns for this project.")
        )
        self._manage_exclusions_btn.clicked.connect(self._open_exclusions_dialog)
        row.addWidget(self._manage_exclusions_btn)
        self._rules_file_btn = QPushButton(_("Rules file..."))
        self._rules_file_btn.setToolTip(
            _("Open the project's file with protected texts and terms (i18n-rules.toml).")
        )
        self._rules_file_btn.clicked.connect(self._open_rules_file)
        row.addWidget(self._rules_file_btn)
        row.addStretch()
        layout.addLayout(row)

        return page

    def _build_rules_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)

        rules_intro = QLabel(
            _(
                "“Run custom rules” checks the patterns under [[rules]] in the project's rules file. "
                "The list holds notes saved in the application settings; they are not checked."
            )
        )
        rules_intro.setWordWrap(True)
        layout.addWidget(rules_intro)

        rules_box = QGroupBox(_("Custom rules"))
        rules_layout = QVBoxLayout(rules_box)

        self._rules_list = QListWidget()
        self._rules_list.itemSelectionChanged.connect(self._update_rules_buttons)
        rules_layout.addWidget(self._rules_list)

        btn_row = QHBoxLayout()
        self._add_rule_btn = QPushButton(_("Add rule…"))
        self._edit_rule_btn = QPushButton(_("Edit…"))
        self._remove_rule_btn = QPushButton(_("Remove"))
        self._add_rule_btn.clicked.connect(self._on_add_rule)
        self._edit_rule_btn.clicked.connect(self._on_edit_rule)
        self._remove_rule_btn.clicked.connect(self._on_remove_rule)
        btn_row.addWidget(self._add_rule_btn)
        btn_row.addWidget(self._edit_rule_btn)
        btn_row.addWidget(self._remove_rule_btn)
        btn_row.addStretch()
        rules_layout.addLayout(btn_row)

        layout.addWidget(rules_box)

        self._run_rules_btn = QPushButton(_("Run custom rules"))
        self._run_rules_btn.setToolTip(
            _("Show the translations that do not meet the rules in the project's rules file.")
        )
        self._run_rules_btn.clicked.connect(self._on_run_custom_rules)
        layout.addWidget(self._run_rules_btn)

        return page

    def _open_exclusions_dialog(self) -> None:
        dlg = QualityReviewExclusionsDialog(
            project_path=self.project_path,
            settings_manager=self.settings_manager,
            parent=self,
        )
        dlg.settings_saved.connect(self._on_exclusions_saved)
        dlg.exec()

    def _open_rules_file(self) -> None:
        """Open the project's rules file in the program the system uses for it."""
        if not self._i18n_manager:
            QMessageBox.warning(self, _("Error"), _("No project or translation manager available."))
            return
        path = self._i18n_manager.get_project_rules_path()
        if not os.path.isfile(path):
            QMessageBox.information(
                self,
                _("Rules file"),
                _("This project has no rules file. To set protected texts and terms, create:\n{0}").format(path),
            )
            return
        try:
            Utils.open_file_location(path)
        except Exception as e:
            QMessageBox.warning(self, _("Error"), _("Could not open {0}: {1}").format(path, e))

    def _open_llm_settings(self) -> None:
        """Open the LLM settings dialog."""
        dialog = LLMSettingsDialog(project_path=self.project_path, parent=self)
        dialog.settings_saved.connect(self.reload_translation_service_settings)
        dialog.exec()

    def _on_exclusions_saved(self) -> None:
        self._refresh_lists_from_settings()
        self._update_settings_dependent_controls()

    def _build_llm_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)

        llm_intro = QLabel(
            _(
                "Optional catalog-wide LLM review sends the translations in batches to your "
                "configured LLM server (with the per-key/all-locales model set in LLM Settings) and lists "
                "its proposals below, with a summary in the report. Requires loaded translations (e.g. Check Status). "
                "Cancel stops between batches; the current request may still finish."
            )
        )
        llm_intro.setWordWrap(True)
        layout.addWidget(llm_intro)
        self._llm_output = QTextEdit()
        self._llm_output.setReadOnly(True)
        self._llm_output.setPlaceholderText(
            _("Progress lines and the final report appear here after you run the analysis.")
        )
        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.addWidget(self._llm_output)
        self._proposal_table = CorrectionTable()
        self._proposal_table.view.doubleClicked.connect(self._on_proposal_double_clicked)
        self._proposal_table.view.selectionModel().selectionChanged.connect(self._update_proposal_buttons)
        splitter.addWidget(self._proposal_table)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 2)
        layout.addWidget(splitter, stretch=1)

        proposal_row = QHBoxLayout()
        self._apply_proposals_btn = QPushButton(_("Apply highlighted"))
        self._apply_proposals_btn.setStyleSheet(AppStyle.get_write_action_button_css())
        self._apply_proposals_btn.setToolTip(
            _("Apply the highlighted proposals and write the translation files")
        )
        self._apply_proposals_btn.clicked.connect(self._on_apply_proposals)
        self._reject_proposals_btn = QPushButton(_("Reject highlighted"))
        self._reject_proposals_btn.setToolTip(_("Remove the highlighted proposals from the list"))
        self._reject_proposals_btn.clicked.connect(self._on_reject_proposals)
        self._show_proposal_btn = QPushButton(_("Go to translation"))
        self._show_proposal_btn.clicked.connect(self._on_show_proposal)
        self._save_proposals_btn = QPushButton(_("Save as correction list"))
        self._save_proposals_btn.setToolTip(_("Save the open proposals of the list as a TSV file"))
        self._save_proposals_btn.clicked.connect(self._on_save_proposals)
        for button in (
            self._apply_proposals_btn, self._reject_proposals_btn, self._show_proposal_btn,
            self._save_proposals_btn,
        ):
            proposal_row.addWidget(button)
        proposal_row.addStretch()
        layout.addLayout(proposal_row)
        self._update_proposal_buttons()

        llm_row = QHBoxLayout()
        self._run_llm_btn = QPushButton(_("Run LLM analysis"))
        self._run_llm_btn.setToolTip(
            _(
                "Uses the LLM server and the per-key/all-locales model from LLM Settings. "
                "May take several minutes."
            )
        )
        self._run_llm_btn.clicked.connect(self._on_run_llm_analysis)
        llm_row.addWidget(self._run_llm_btn)
        self._cancel_llm_btn = QPushButton(_("Cancel"))
        self._cancel_llm_btn.setEnabled(False)
        self._cancel_llm_btn.setToolTip(_("Request stop after the current batch completes."))
        self._cancel_llm_btn.clicked.connect(self._on_cancel_llm_analysis)
        llm_row.addWidget(self._cancel_llm_btn)
        self._llm_settings_btn = QPushButton(_("LLM Settings"))
        self._llm_settings_btn.clicked.connect(self._open_llm_settings)
        self._llm_settings_btn.setToolTip(_("Configure LLM translation prompt template"))
        llm_row.addWidget(self._llm_settings_btn)
        self._simulate_llm_btn = QPushButton(_("Simulate (no network)"))
        self._simulate_llm_btn.setToolTip(
            _(
                "Runs the same background worker/thread lifecycle as a real review, but "
                "answers every model call locally and instantly instead of calling the LLM -- "
                "no network calls, no LLM credits used. For re-testing the review pipeline "
                "itself (e.g. after changing its threading code) without paying for a real run."
            )
        )
        self._simulate_llm_btn.clicked.connect(self._on_run_simulated_llm_analysis)
        llm_row.addWidget(self._simulate_llm_btn)
        llm_row.addStretch()
        layout.addLayout(llm_row)

        return page

    def _can_edit_settings(self) -> bool:
        return bool(self.project_path and self.settings_manager)

    def _update_settings_dependent_controls(self) -> None:
        can = self._can_edit_settings()
        for b in (
            self._add_rule_btn,
            self._edit_rule_btn,
            self._remove_rule_btn,
            self._manage_exclusions_btn,
        ):
            b.setEnabled(can)
        if not can:
            tip = _("Select a project with settings support.")
            for b in (
                self._add_rule_btn,
                self._manage_exclusions_btn,
            ):
                b.setToolTip(tip)
        else:
            self._add_rule_btn.setToolTip("")
            self._manage_exclusions_btn.setToolTip("")
        self._update_rules_buttons()
        has_mgr = self._i18n_manager is not None
        self._run_rules_btn.setEnabled(has_mgr)
        has_catalog = has_mgr and bool(self._i18n_manager.translations)
        llm_running = self._llm_thread is not None and self._llm_thread.isRunning()
        self._run_llm_btn.setEnabled(has_catalog and not llm_running)
        self._simulate_llm_btn.setEnabled(not llm_running)
        self._cancel_llm_btn.setEnabled(llm_running)
        self._export_filtered_btn.setEnabled(bool(self._heuristic_rows))

    def _update_rules_buttons(self) -> None:
        if not self._can_edit_settings():
            self._edit_rule_btn.setEnabled(False)
            self._remove_rule_btn.setEnabled(False)
            return
        sel = self._rules_list.currentItem() is not None
        self._edit_rule_btn.setEnabled(sel)
        self._remove_rule_btn.setEnabled(sel)

    def set_project_path(self, project_path: Optional[str]) -> None:
        if project_path != self.project_path:
            self._simulated = None
            self._llm_result_wanted = False
            self._set_proposals([])
        self.project_path = project_path
        self._refresh_lists_from_settings()
        self._update_settings_dependent_controls()

    def set_i18n_manager(self, manager: Optional["I18NManager"]) -> None:
        self._i18n_manager = manager
        self._update_settings_dependent_controls()

    def load_exclusions(self, msgids: Set[str]) -> None:
        """Legacy: merge with stored settings via refresh instead."""
        self._excluded_msgids = set(msgids)

    def refresh_placeholder_lists(self) -> None:
        self._refresh_lists_from_settings()
        self._update_settings_dependent_controls()

    def _refresh_lists_from_settings(self) -> None:
        self._excluded_msgids = set()
        self._latin_ignore_patterns = set()
        self._custom_rules = []
        if not self.project_path or not self.settings_manager:
            self._populate_rules_list_widget()
            return

        self._excluded_msgids = set(
            self.settings_manager.get_quality_review_excluded_msgids(self.project_path)
        )
        self._latin_ignore_patterns = set(
            self.settings_manager.get_quality_review_script_ignore_patterns(
                self.project_path
            )
        )
        raw_rules = self.settings_manager.get_quality_review_custom_rules(self.project_path)
        self._custom_rules = [dict(r) for r in raw_rules if isinstance(r, dict)]
        self._populate_rules_list_widget()

    def _populate_rules_list_widget(self) -> None:
        self._rules_list.clear()
        for rule in self._custom_rules:
            name = str(rule.get("name") or rule.get("label") or _("(unnamed rule)"))
            desc = str(rule.get("description") or rule.get("note") or "")
            display = name if not desc else f"{name} — {desc[:80]}{'…' if len(desc) > 80 else ''}"
            item = QListWidgetItem(display)
            item.setData(Qt.ItemDataRole.UserRole, rule)
            item.setToolTip(desc or name)
            self._rules_list.addItem(item)

    def _save_custom_rules(self) -> bool:
        if not self._can_edit_settings():
            return False
        return self.settings_manager.save_quality_review_custom_rules(
            self.project_path, list(self._custom_rules)
        )

    def _prompt_rule_fields(
        self, title: str, name_default: str = "", desc_default: str = ""
    ) -> Optional[tuple[str, str]]:
        name, ok = QInputDialog.getText(
            self,
            title,
            _("Rule name:"),
            text=name_default,
        )
        if not ok:
            return None
        name = (name or "").strip()
        if not name:
            QMessageBox.warning(self, _("Error"), _("Rule name cannot be empty."))
            return None
        desc, ok2 = QInputDialog.getMultiLineText(
            self,
            title,
            _("Description or notes (optional):"),
            desc_default,
        )
        if not ok2:
            return None
        return name, (desc or "").strip()

    def _on_add_rule(self) -> None:
        if not self._can_edit_settings():
            return
        fields = self._prompt_rule_fields(_("Add rule"))
        if fields is None:
            return
        name, desc = fields
        rule = {"name": name, "description": desc}
        self._custom_rules.append(rule)
        if not self._save_custom_rules():
            self._custom_rules.pop()
            QMessageBox.warning(self, _("Error"), _("Could not save custom rules."))
            return
        self._populate_rules_list_widget()
        self._update_settings_dependent_controls()

    def _on_edit_rule(self) -> None:
        if not self._can_edit_settings():
            return
        row = self._rules_list.currentRow()
        if row < 0 or row >= len(self._custom_rules):
            return
        rule = self._custom_rules[row]
        name0 = str(rule.get("name") or "")
        desc0 = str(rule.get("description") or rule.get("note") or "")
        fields = self._prompt_rule_fields(_("Edit rule"), name0, desc0)
        if fields is None:
            return
        name, desc = fields
        new_rule = {"name": name, "description": desc}
        old = self._custom_rules[row]
        self._custom_rules[row] = new_rule
        if not self._save_custom_rules():
            self._custom_rules[row] = old
            QMessageBox.warning(self, _("Error"), _("Could not save custom rules."))
            return
        self._populate_rules_list_widget()
        self._update_settings_dependent_controls()

    def _on_remove_rule(self) -> None:
        if not self._can_edit_settings():
            return
        row = self._rules_list.currentRow()
        if row < 0 or row >= len(self._custom_rules):
            return
        rule = self._custom_rules[row]
        name = str(rule.get("name") or "")
        reply = QMessageBox.question(
            self,
            _("Remove rule"),
            _("Remove this rule?\n\n{0}").format(name),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        removed = self._custom_rules.pop(row)
        if not self._save_custom_rules():
            self._custom_rules.insert(row, removed)
            QMessageBox.warning(self, _("Error"), _("Could not save custom rules."))
            return
        self._populate_rules_list_widget()
        self._update_settings_dependent_controls()

    def _on_run_custom_rules(self) -> None:
        if not self._i18n_manager or not self._i18n_manager.translations:
            QMessageBox.warning(
                self,
                _("Error"),
                _("Load translation data first (e.g. Check Status on the main window)."),
            )
            return
        rules = self._i18n_manager.load_project_rules()
        self._warn_about_rule_errors(rules.errors)
        if not rules.custom_rules:
            QMessageBox.information(
                self,
                _("Custom rules"),
                _("The project's rules file has no valid [[rules]] section:\n{0}").format(
                    self._i18n_manager.get_project_rules_path()
                ),
            )
            return

        from i18n.translation_quality_review import run_custom_rules

        locales = list(self._i18n_manager.locales)
        default_locale = self._i18n_manager.default_locale
        findings = run_custom_rules(
            self._i18n_manager.translations,
            locales,
            default_locale,
            rules.custom_rules,
            frozenset(self._excluded_msgids),
        )
        if not findings.findings:
            QMessageBox.information(
                self,
                _("Custom rules"),
                _("All translations meet the rules."),
            )
            return
        self._show_findings(findings)
        self._tabs.setCurrentIndex(0)

    def _warn_about_rule_errors(self, errors) -> None:
        if errors:
            QMessageBox.warning(
                self,
                _("Rules file"),
                _("The rules file has errors. Only its valid parts were used:\n{0}").format("\n".join(errors)),
            )

    def _show_findings(self, findings: TranslationQualityFindings) -> None:
        self._heuristic_rows = self._build_heuristic_rows(findings)
        self._sync_filter_options_from_rows()
        self._apply_heuristic_filters()
        self._update_settings_dependent_controls()

    def _disconnect_heuristic_worker(self) -> None:
        w = self._heuristic_worker
        if w is None:
            return
        try:
            w.finished.disconnect(self._on_heuristic_worker_finished)
        except (TypeError, RuntimeError):
            pass
        self._heuristic_worker = None

    def _cleanup_llm_thread(self) -> None:
        """Drop our references once the QThread has actually stopped running.

        Connected to ``thread.finished``, not ``worker.finished``: ``worker.finished`` fires the
        instant ``worker.run()`` returns, which is *before* the QThread's own event loop has
        processed ``quit()`` and unwound -- ``isRunning()`` can still be True at that point.
        ``self._llm_thread`` is an un-parented QThread, so clearing this (its last Python
        reference) makes PyQt delete the underlying C++ object immediately; deleting a QThread
        while it isRunning() aborts the whole process ("QThread: Destroyed while thread is still
        running"). ``thread.finished`` only fires once the thread has truly finished, so clearing
        here is safe.
        """
        self._llm_worker = None
        self._llm_thread = None
        self._update_settings_dependent_controls()

    def _on_llm_progress(self, line: str) -> None:
        self._llm_output.append(line)

    def _on_llm_finished(self, result: object) -> None:
        self._run_llm_btn.setText(_("Run LLM analysis"))
        self._simulate_llm_btn.setText(_("Simulate (no network)"))
        if isinstance(result, CatalogLlmReviewResult):
            cr = result
            if self._llm_result_wanted:
                findings = sorted(cr.findings, key=lambda finding: SEVERITIES.index(finding.severity))
                self._set_proposals([finding.to_row() for finding in findings])
            if cr.final_report.strip():
                self._llm_output.append("")
                self._llm_output.append(_("--- Final report ---"))
                self._llm_output.append(cr.final_report)
            if cr.error_message:
                if cr.cancelled:
                    QMessageBox.information(
                        self,
                        _("LLM review"),
                        cr.error_message,
                    )
                else:
                    QMessageBox.warning(
                        self,
                        _("LLM review"),
                        cr.error_message,
                    )
        # Reference cleanup happens in _cleanup_llm_thread(), via thread.finished (see there) --
        # not here, since worker.finished fires too early to safely drop the QThread reference.

    def _set_proposals(self, rows: list[dict[str, str]]) -> None:
        self._proposals = rows
        self._proposal_table.set_corrections(self._compare_proposals(rows))
        self._update_proposal_buttons()

    def is_reading_catalog(self) -> bool:
        """Whether the heuristic analysis is running, which reads the catalog in memory again."""
        return self._heuristic_worker is not None

    def open_proposals(self) -> list[dict[str, str]]:
        """The proposals of the last real review that are neither rejected nor in the catalog yet."""
        if self._simulated:
            return []
        return [
            dict(correction.row) for correction in self._compare_proposals(self._proposals)
            if correction.is_selectable
        ]

    def _compare_proposals(self, rows: list[dict[str, str]]) -> list:
        """The proposals compared with the texts that the catalog has now."""
        manager = self._i18n_manager
        if self._simulated:
            translations, locales, default_locale = self._simulated
        elif rows and manager:
            translations, locales, default_locale = manager.translations, manager.locales, manager.default_locale
        else:
            return []
        checker = create_checker(translations, default_locale, self.settings_manager, self.project_path or "")
        return compare_rows(rows, translations, locales, checker)

    def _update_proposal_buttons(self, *_args) -> None:
        highlighted = bool(self._proposal_table.highlighted())
        self._apply_proposals_btn.setEnabled(highlighted and not self._simulated)
        self._reject_proposals_btn.setEnabled(highlighted)
        self._show_proposal_btn.setEnabled(highlighted)
        self._save_proposals_btn.setEnabled(bool(self._proposals))

    def _on_apply_proposals(self) -> None:
        """Apply the highlighted proposals whose text is still the one that was reviewed."""
        if self._simulated:
            return
        # Compared again: the text can have been edited since the table was filled.
        corrections = self._compare_proposals([c.row for c in self._proposal_table.highlighted()])
        applied = [correction for correction in corrections if correction.is_selectable]
        changes_by_locale: dict[str, list] = {}
        for correction in applied:
            changes_by_locale.setdefault(correction.row["locale"], []).append(
                (correction.key, correction.row["proposed"])
            )
        for locale, changes in changes_by_locale.items():
            self.translation_updated.emit(locale, changes)
            for key, text in changes:
                self._i18n_manager.translations[key].add_translation(locale, text)
        self._set_proposals(self._proposals)
        if len(applied) < len(corrections):
            QMessageBox.information(
                self,
                _("LLM review"),
                _("Applied: {0}\nNot applied: {1}. The status in the table names the reason.").format(
                    len(applied), len(corrections) - len(applied)
                ),
            )

    def _on_reject_proposals(self) -> None:
        corrections = self._proposal_table.highlighted()
        rejected = {id(correction.row) for correction in corrections}
        self._proposals = [row for row in self._proposals if id(row) not in rejected]
        self._proposal_table.remove(corrections)
        self._update_proposal_buttons()

    def _on_show_proposal(self) -> None:
        highlighted = self._proposal_table.highlighted()
        if highlighted:
            self._show_translation(highlighted[0])

    def _on_proposal_double_clicked(self, index) -> None:
        self._show_translation(self._proposal_table.correction_at(index))

    def _show_translation(self, correction) -> None:
        self.navigate_to_all_translations_requested.emit(correction.key, correction.row["locale"])

    def _on_save_proposals(self) -> None:
        rows = [
            correction.row for correction in self._compare_proposals(self._proposals)
            if correction.status != CorrectionStatus.DONE
        ]
        save_rows(
            self, rows, _("Export Correction List"), os.path.join(self.project_path or "", "corrections.tsv")
        )

    def _on_cancel_llm_analysis(self) -> None:
        if self._llm_worker:
            self._llm_worker.cancel()
            self._cancel_llm_btn.setEnabled(False)
            self._llm_output.append(
                _(
                    "Cancellation requested — will stop after the current batch/request "
                    "completes (the LLM call in progress cannot be interrupted mid-flight)."
                )
            )

    def _launch_llm_worker(self, worker: "_CatalogLlmWorker") -> None:
        """Wire up and start a ``_CatalogLlmWorker`` on its own ``QThread``.

        Shared by ``_on_run_llm_analysis`` (real review) and
        ``_on_run_simulated_llm_analysis`` (fake, instant LLM, see ``_FakeInstantLlm``) so both
        exercise the exact same thread lifecycle -- see ``_cleanup_llm_thread`` for why cleanup
        must be gated on ``thread.finished`` rather than ``worker.finished``.
        """
        thread = QThread()
        worker.moveToThread(thread)
        self._llm_worker = worker
        self._llm_thread = thread

        thread.started.connect(worker.run)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._cleanup_llm_thread)
        worker.finished.connect(self._on_llm_finished)
        worker.progress.connect(self._on_llm_progress)

        thread.start()
        # Must run after thread.start(): _update_settings_dependent_controls() enables Cancel
        # based on self._llm_thread.isRunning(), which is only true once the thread has started.
        self._update_settings_dependent_controls()

    def _on_run_llm_analysis(self) -> None:
        if not self._i18n_manager or not self._i18n_manager.translations:
            QMessageBox.warning(
                self,
                _("Error"),
                _("Load translation data first (e.g. Check Status on the main window)."),
            )
            return
        if self._llm_thread and self._llm_thread.isRunning():
            return

        self._llm_output.clear()
        self._llm_output.append(_("Starting catalog LLM review…"))

        self._simulated = None
        self._set_proposals([])
        self._llm_result_wanted = True
        project_path = self.project_path or ""
        worker = _CatalogLlmWorker(
            self._i18n_manager.translations,
            list(self._i18n_manager.locales),
            self._i18n_manager.default_locale,
            self.settings_manager,
            project_path,
            translation_files=self._i18n_manager.list_translation_file_paths(),
        )
        self._run_llm_btn.setText(_("Running…"))
        self._launch_llm_worker(worker)

    @staticmethod
    def _simulated_catalog():
        """Small in-memory catalog for ``_on_run_simulated_llm_analysis`` when no real project
        is loaded, so the simulate button always has something to batch/review."""
        from i18n.translation_group import TranslationGroup

        groups = {}
        for i in range(3):
            g = TranslationGroup(f"simulated.key.{i}", is_in_base=True)
            g.default_locale = "en"
            g.add_translation("en", f"Simulated source string {i}")
            g.add_translation("de", f"Simulierter Zielstring {i}")
            groups[g.key] = g
        return groups, ["en", "de"], "en"

    def _on_run_simulated_llm_analysis(self) -> None:
        """Smoke-test the worker/QThread lifecycle with a fake, instant LLM.

        No network calls, no LLM credits spent -- see ``_FakeInstantLlm``. Uses the loaded
        project's real catalog (for a realistic batch count) if one is loaded, otherwise a tiny
        synthetic one, so this always works standalone.
        """
        if self._llm_thread and self._llm_thread.isRunning():
            return

        if self._i18n_manager and self._i18n_manager.translations:
            translations = self._i18n_manager.translations
            locales = list(self._i18n_manager.locales)
            default_locale = self._i18n_manager.default_locale
        else:
            translations, locales, default_locale = self._simulated_catalog()

        self._llm_output.clear()
        self._llm_output.append(_("Starting simulated LLM review (no network, no credits)…"))
        self._simulated = (translations, locales, default_locale)
        self._llm_result_wanted = True
        self._set_proposals([])

        worker = _CatalogLlmWorker(
            translations,
            locales,
            default_locale,
            self.settings_manager,
            self.project_path or "",
            llm_override=_FakeInstantLlm(),
        )
        self._simulate_llm_btn.setText(_("Running…"))
        self._launch_llm_worker(worker)

    def _on_run_heuristic_analysis(self) -> None:
        if not self.project_path or not self._i18n_manager:
            QMessageBox.warning(self, _("Error"), _("No project or translation manager available."))
            return

        self._disconnect_heuristic_worker()

        intro = (
            self.settings_manager.get_intro_details()
            if self.settings_manager
            else None
        )
        self._run_heuristic_btn.setEnabled(False)
        self._run_heuristic_btn.setText(_("Running…"))

        worker = TranslationWorker(
            self.project_path,
            TranslationAction.QUALITY_REVIEW,
            intro_details=intro,
            manager=self._i18n_manager,
        )
        self._heuristic_worker = worker
        worker.finished.connect(self._on_heuristic_worker_finished)
        worker.start()

    def _on_heuristic_worker_finished(self, results: TranslationManagerResults) -> None:
        self._run_heuristic_btn.setEnabled(True)
        self._run_heuristic_btn.setText(_("Run heuristic analysis"))
        self._disconnect_heuristic_worker()

        if not results.action_successful:
            QMessageBox.warning(
                self,
                _("Error"),
                results.error_message or _("Quality review failed."),
            )
            return

        self._warn_about_rule_errors(results.project_rule_errors)

        qf = results.quality_findings
        if not qf or not qf.findings:
            self._heuristic_rows = []
            self._heuristic_table.setRowCount(0)
            self._set_multi_select_items(self._filter_locale_combo, [])
            self._set_multi_select_items(self._filter_signal_combo, [])
            self._update_settings_dependent_controls()
            QMessageBox.information(
                self,
                _("Quality review"),
                _("No advisory findings for the current built-in heuristics."),
            )
            return

        self._show_findings(qf)

    def _on_app_about_to_quit(self) -> None:
        """Give the catalog LLM thread a bounded chance to stop before the process tears down.

        closeEvent() deliberately does *not* wait here (see its comment): a normal window close
        just detaches this window and lets the thread finish/clean up on its own, whenever that
        turns out to be. At real application exit there is no "later" left for that -- once
        aboutToQuit returns, Qt starts destroying QThread objects, and destroying one that is
        still isRunning() (e.g. blocked in the in-flight HTTP call) aborts the whole process
        with "QThread: Destroyed while thread is still running" rather than raising a catchable
        Python exception. So this is the one place a bounded wait (with a forced terminate() as
        a last resort) is worth the brief delay on quit.
        """
        if self._llm_worker:
            self._llm_worker.cancel()
        thread = self._llm_thread
        if thread and thread.isRunning():
            thread.quit()
            if not thread.wait(5000):
                logger.warning("LLM review thread did not stop before app exit; terminating it.")
                thread.terminate()
                thread.wait()

    def closeEvent(self, event) -> None:
        self._disconnect_heuristic_worker()
        if self._llm_worker and self._llm_thread and self._llm_thread.isRunning():
            self._llm_worker.cancel()
            # Detach rather than block: the current in-flight LLM request can't be interrupted
            # mid-call (the worker does not cancel it, and it can wait up to a several-minute
            # timeout), so waiting here would freeze the whole app on close. Disconnect the
            # signals that touch this widget so a 'finished'/'progress' emission arriving after
            # the window is gone doesn't try to update a closed window; the worker/thread still
            # clean themselves up via their own finished -> quit/deleteLater connections once
            # the in-flight request settles or the next batch checks the cancel flag.
            try:
                self._llm_worker.finished.disconnect(self._on_llm_finished)
            except (TypeError, RuntimeError):
                pass
            try:
                self._llm_worker.progress.disconnect(self._on_llm_progress)
            except (TypeError, RuntimeError):
                pass
        super().closeEvent(event)

    def _heuristic_row_key_and_locale(self, row: int) -> tuple[Optional[TranslationKey], Optional[str]]:
        key_item = self._heuristic_table.item(row, 0)
        locales_item = self._heuristic_table.item(row, 1)
        if not key_item:
            return None, None
        key = key_item.data(Qt.ItemDataRole.UserRole)
        if key is None:
            return None, None
        # "Locales" may list several affected locales (see _grouped_locale_finding); navigate to
        # the first one, same as the "Locale value" column's own fallback resolution.
        locales_text = locales_item.text().strip() if locales_item else ""
        first_locale = locales_text.replace(";", ",").split(",", 1)[0].strip()
        return key, first_locale or None

    def _on_heuristic_cell_double_clicked(self, row: int, _col: int) -> None:
        key, locale = self._heuristic_row_key_and_locale(row)
        if key is not None:
            self.navigate_to_all_translations_requested.emit(key, locale)

    def _on_heuristic_context_menu(self, position) -> None:
        item = self._heuristic_table.itemAt(position)
        if not item:
            return
        self._show_heuristic_row_context_menu(
            item.row(), self._heuristic_table.mapToGlobal(position)
        )

    def _on_heuristic_frozen_context_menu(self, position) -> None:
        frozen = self._heuristic_table._frozen_table
        index = frozen.indexAt(position)
        if not index.isValid():
            return
        self._show_heuristic_row_context_menu(
            index.row(), frozen.viewport().mapToGlobal(position)
        )

    def _show_heuristic_row_context_menu(self, row: int, global_pos) -> None:
        key, locale = self._heuristic_row_key_and_locale(row)
        if key is None:
            return
        menu = QMenu(self)
        act = QAction(_("Open in All Translations"), self)
        act.triggered.connect(
            lambda checked=False, k=key, loc=locale: self.navigate_to_all_translations_requested.emit(
                k, loc
            )
        )
        menu.addAction(act)
        menu.exec(global_pos)

    @staticmethod
    def _locales_referenced_by_heuristic_row(row: dict[str, Any]) -> set[str]:
        loc = (row.get("locale") or "").strip()
        if loc:
            return {loc}
        out: set[str] = set()
        for part in (row.get("notes") or "").replace(";", ",").split(","):
            token = part.strip()
            if token:
                out.add(token)
        return out

    def _build_heuristic_rows(self, qf: TranslationQualityFindings) -> list[dict[str, Any]]:
        rows = qf.findings
        out: list[dict[str, Any]] = []
        catalog = (
            self._i18n_manager.translations
            if self._i18n_manager
            else {}
        )
        default_loc = (
            self._i18n_manager.default_locale
            if self._i18n_manager
            else ""
        )
        for f in rows:
            key = TranslationKey(f.key_msgid, context=f.key_context or "")
            group = catalog.get(key)
            default_text = ""
            locale_text = ""
            notes = f.notes or ""
            if group is not None:
                default_text = group.get_translation(default_loc) or ""
                loc_for_value = (f.locale or "").strip()
                if not loc_for_value and notes:
                    first = notes.split(",", 1)[0].strip()
                    loc_for_value = first.split(";", 1)[0].strip()
                if loc_for_value:
                    locale_text = group.get_translation(loc_for_value) or ""
            kind = f.signal
            det = f.detail or kind.get_display_details()
            if group is not None and not group.is_in_base:
                det = _("Stale entry, not in the base file.") + " " + det
            out.append(
                {
                    "key_obj": key,
                    "key_msgid": f.key_msgid,
                    "locale": f.locale,
                    "notes": notes,
                    # Displayed "Locales" column: a single-locale finding (if any heuristic ever
                    # sets f.locale again) falls back to that; group-scoped findings (all
                    # built-ins today) use the comma-separated notes list.
                    "locales": (f.locale or notes),
                    "default_text": default_text,
                    "locale_text": locale_text,
                    "signal_name": kind.get_display_name(),
                    "detail": det,
                }
            )
        return out

    def _render_heuristic_rows(self, rows: list[dict[str, Any]]) -> None:
        self._with_table_updates_blocked(lambda: self._fill_heuristic_table(rows), self._heuristic_table)

    def _fill_heuristic_table(self, rows: list[dict[str, Any]]) -> None:
        hdr = self._heuristic_table.horizontalHeader()
        sort_col = hdr.sortIndicatorSection()
        sort_order = hdr.sortIndicatorOrder()
        self._heuristic_table.setSortingEnabled(False)
        self._heuristic_table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            k_item = QTableWidgetItem(r["key_msgid"])
            k_item.setData(Qt.ItemDataRole.UserRole, r["key_obj"])
            k_item.setToolTip(r["key_msgid"])
            self._heuristic_table.setItem(i, 0, k_item)
            locales_item = QTableWidgetItem(r["locales"])
            locales_item.setToolTip(r["locales"])
            self._heuristic_table.setItem(i, 1, locales_item)
            def_item = QTableWidgetItem(r["default_text"])
            def_item.setToolTip(r["default_text"])
            self._heuristic_table.setItem(i, 2, def_item)
            loc_item = QTableWidgetItem(r["locale_text"])
            loc_item.setToolTip(r["locale_text"])
            self._heuristic_table.setItem(i, 3, loc_item)
            self._heuristic_table.setItem(i, 4, QTableWidgetItem(r["signal_name"]))
            det_item = QTableWidgetItem(r["detail"])
            det_item.setToolTip(r["detail"])
            self._heuristic_table.setItem(i, 5, det_item)
        self._heuristic_table.setSortingEnabled(True)
        if sort_col >= 0:
            self._heuristic_table.sortItems(sort_col, sort_order)
        if hasattr(self._heuristic_table, "updateFrozenColumn"):
            self._heuristic_table.updateFrozenColumn()

    def _create_multi_select_combo(self, placeholder: str) -> QComboBox:
        combo = QComboBox(self)
        combo.setEditable(True)
        line = combo.lineEdit()
        if line:
            line.setReadOnly(True)
            line.setPlaceholderText(placeholder)
        model = combo.model()
        if model is not None:
            model.itemChanged.connect(lambda _item=None, c=combo: self._on_multi_select_changed(c))
        return combo

    def _on_multi_select_changed(self, combo: QComboBox) -> None:
        self._update_multi_select_combo_text(combo)
        self._apply_heuristic_filters()

    def _set_multi_select_items(self, combo: QComboBox, values: list[str]) -> None:
        selected = self._selected_multi_select_values(combo)
        model = combo.model()
        if model is None:
            return
        model.blockSignals(True)
        combo.clear()
        for value in values:
            item = QStandardItem(value)
            item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
            item.setData(
                Qt.CheckState.Checked if value in selected else Qt.CheckState.Unchecked,
                Qt.ItemDataRole.CheckStateRole,
            )
            model.appendRow(item)
        model.blockSignals(False)
        self._update_multi_select_combo_text(combo)

    def _selected_multi_select_values(self, combo: QComboBox) -> set[str]:
        out: set[str] = set()
        model = combo.model()
        if model is None:
            return out
        for i in range(model.rowCount()):
            item = model.item(i)
            if item and item.checkState() == Qt.CheckState.Checked:
                out.add(item.text())
        return out

    def _update_multi_select_combo_text(self, combo: QComboBox) -> None:
        selected = sorted(self._selected_multi_select_values(combo))
        line = combo.lineEdit()
        if line is None:
            return
        if not selected:
            line.setText(_("All"))
            return
        if len(selected) <= 2:
            line.setText(", ".join(selected))
            return
        line.setText(_("{0} selected").format(len(selected)))

    def _sync_filter_options_from_rows(self) -> None:
        locales: set[str] = set()
        for r in self._heuristic_rows:
            locales.update(self._locales_referenced_by_heuristic_row(r))
        locales = sorted(locales)
        signals = sorted({r["signal_name"] for r in self._heuristic_rows})
        self._set_multi_select_items(self._filter_locale_combo, locales)
        self._set_multi_select_items(self._filter_signal_combo, signals)

    @staticmethod
    def _matches_filter(value: str, needle: str) -> bool:
        if not needle:
            return True
        return needle.casefold() in (value or "").casefold()

    def _apply_heuristic_filters(self) -> None:
        rows = self._heuristic_rows
        key_filter = (self._filter_key_edit.text() or "").strip()
        default_filter = (self._filter_default_edit.text() or "").strip()
        locale_val_filter = (self._filter_locale_value_edit.text() or "").strip()
        detail_filter = (self._filter_detail_edit.text() or "").strip()
        locale_selected = self._selected_multi_select_values(self._filter_locale_combo)
        signal_selected = self._selected_multi_select_values(self._filter_signal_combo)

        filtered = []
        for r in rows:
            row_locales = self._locales_referenced_by_heuristic_row(r)
            if locale_selected and not (row_locales & locale_selected):
                continue
            if signal_selected and r["signal_name"] not in signal_selected:
                continue
            if not self._matches_filter(r["key_msgid"], key_filter):
                continue
            if not self._matches_filter(r["default_text"], default_filter):
                continue
            if not self._matches_filter(r["locale_text"], locale_val_filter):
                continue
            if detail_filter and not (
                self._matches_filter(r["detail"], detail_filter)
                or self._matches_filter(r["notes"], detail_filter)
            ):
                continue
            filtered.append(r)
        self._render_heuristic_rows(filtered)

    def _on_export_filtered_tsv(self) -> None:
        if self._heuristic_table.rowCount() == 0:
            QMessageBox.information(self, _("Export TSV"), _("No filtered rows to export."))
            return
        default_name = os.path.join(self.project_path or "", "quality_review_findings.tsv")
        path, selected_filter = QFileDialog.getSaveFileName(
            self,
            _("Export filtered findings as TSV"),
            default_name,
            _("TSV files (*.tsv);;All files (*.*)"),
        )
        if not selected_filter:
            selected_filter = ""
        if not path:
            return
        # Same labels as the table's header row; the cells below are copied from that table.
        headers = [
            _("Key"),
            _("Locales"),
            _("Default locale value"),
            _("Locale value"),
            _("Signal"),
            _("Detail"),
        ]
        try:
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write("\t".join(headers) + "\n")
                for row in range(self._heuristic_table.rowCount()):
                    cols = []
                    for col in range(self._heuristic_table.columnCount()):
                        item = self._heuristic_table.item(row, col)
                        txt = item.text() if item else ""
                        txt = txt.replace("\t", " ").replace("\r", " ").replace("\n", " ")
                        cols.append(txt)
                    f.write("\t".join(cols) + "\n")
            QMessageBox.information(
                self,
                _("Export TSV"),
                _("Exported {0} row(s) to:\n{1}").format(
                    self._heuristic_table.rowCount(),
                    path,
                ),
            )
        except Exception as e:
            QMessageBox.warning(self, _("Export TSV"), _("Could not export TSV:\n{0}").format(str(e)))

    def _on_unicode_highlight_help(self) -> None:
        QMessageBox.information(
            self,
            _("IDE glyph highlight help"),
            _(
                "Your IDE may highlight visually confusable Unicode glyphs (for security / typo prevention), "
                "which is separate from this app's script heuristics. A highlighted character is not always "
                "wrong for the target language."
            ) + "\n\n" +
            _(  
                "Important: this highlighting can look inconsistent in non-English translation text and may not "
                "match language expectations. If something looks suspicious, trust Unicode code points and script "
                "names (for example, U+0435 CYRILLIC SMALL LETTER IE vs U+0065 LATIN SMALL LETTER E), not visual shape."
            ) + "\n\n" +
            _(
                "For more details see the test method `test_codepoint_clarity_for_confusables` in `tests/test_translation_quality_review.py`."
            ) + "\n\n" +
            _(
                "In Cursor/VS Code the confusable character highlighting is controlled by editor.unicodeHighlight settings, especially:\n"
                "- editor.unicodeHighlight.ambiguousCharacters\n"
                "- editor.unicodeHighlight.allowedLocales\n"
                "- editor.unicodeHighlight.allowedCharacters"
            ) + "\n\n" +
            _(
                "Quality Review findings are based on actual Unicode script values loaded from translation files."
            ),
        )

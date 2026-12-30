import sys

if "--smoke-test" in sys.argv[1:]:
    # Before any other app import: modules resolve their paths as they load.
    from utils.smoke_test import isolate_environment
    isolate_environment()

from datetime import datetime
import os
from typing import Optional

from PyQt6.QtWidgets import (QApplication, QWidget, QVBoxLayout, 
                            QHBoxLayout, QPushButton, QLabel, QFileDialog, 
                            QTextEdit, QTabWidget, QMessageBox, QFrame, QProgressDialog,
                            QComboBox)
from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QIcon

from i18n.i18n_manager import I18NManager
from i18n.python.python_i18n_manager import POT_DOMAIN_SETTING
from i18n.translation_group import TranslationKey
from i18n.translation_manager_results import TranslationManagerResults, TranslationAction
from lib.multi_display import SmartMainWindow
from ui.translation_windows.all_translations_window import AllTranslationsWindow
from ui.app_style import AppStyle
from ui.bulk_pot_analysis_window import BulkPotAnalysisWindow
from ui.cross_project_analysis_window import CrossProjectAnalysisWindow
from ui.translation_windows.outstanding_items.window import OutstandingItemsWindow
from ui.quality_review_exclusions_dialog import QualityReviewExclusionsDialog
from ui.plural_loss_prompt import confirm_plural_loss
from ui.recent_projects_dialog import RecentProjectsDialog
from ui.setup_translation_project_window import SetupTranslationProjectWindow
from ui.stats_widget import StatsWidget
from ui.translation_chat_window import OpenProject, TranslationChatWindow, UnsavedEdits
from ui.translation_windows.translation_quality_review_window import TranslationQualityReviewWindow
from ui.qt_message_log import install_qt_message_handler
from utils.app_paths import resource_path
from utils.build_maintenance import start_build_maintenance
from utils.crash_log import enable_fault_log
from utils.globals import ProjectType
from utils.logging_setup import get_logger
from utils.project_detector import ProjectDetector
from utils.settings_manager import SettingsManager
from utils.translations import _
from utils.version import describe
from workers.translation_worker import TranslationWorker

logger = get_logger("main_window")

class MainWindow(SmartMainWindow):
    #: A build's startup check found its source checkout has changed; carries
    #: the detail. Emitted from a background thread.
    source_drift = pyqtSignal(str)

    def __init__(self):
        super().__init__(restore_geometry=True)
        logger.debug("Initializing MainWindow")
        self._source_drift_box = None
        self.source_drift.connect(self._notify_source_drift)
        self.setWindowTitle(_("i18n Translation Manager"))
        _icon_path = resource_path("assets", "icon.svg")
        if os.path.exists(_icon_path):
            self.setWindowIcon(QIcon(_icon_path))
        
        # Default size; restore_window_geometry() may override with cached position/size
        screen = QApplication.primaryScreen().geometry()
        self.setMinimumSize(int(screen.width() * 0.8), int(screen.height() * 0.8))  # 80% of screen size
        self.resize(int(screen.width() * 0.9), int(screen.height() * 0.9))  # 90% of screen size

        # Initialize settings manager
        self.settings_manager = SettingsManager()

        # Initialize state
        self.current_project = None
        self.locales = None
        self.outstanding_window = None
        self.quality_review_window = None
        self.all_translations_window = None
        self.chat_window = None
        self.i18n_manager = None  # Store I18NManager instance
        self.worker = None
        self._task_running = False
        self._task_progress_dialog = None
        self._last_latest_translation_file_mtime: Optional[datetime] = None
        # True while the status log was started by a project load (cleared with the log on project removal).
        self._status_log_from_project_load = False

        # Initialize debounce timer for translation updates
        self.update_timer = QTimer()
        self.update_timer.setSingleShot(True)
        self.update_timer.timeout.connect(self.process_batched_updates)
        self.pending_updates = {}  # Dictionary to store pending updates by locale
        self.pending_deletions = set()  # Translation keys deleted from editor windows

        # Main widget and layout
        main_widget = QWidget()
        self.setCentralWidget(main_widget)
        layout = QVBoxLayout(main_widget)

        # Project selection with frame
        project_frame = QFrame()
        project_frame.setFrameStyle(QFrame.Shape.StyledPanel | QFrame.Shadow.Raised)
        project_layout = QVBoxLayout(project_frame)

        # Project title
        title_layout = QHBoxLayout()
        title_label = QLabel(_("Current Project:"))
        title_label.setStyleSheet("font-weight: bold; font-size: 14px;")
        self.project_label = QLabel(_("No project selected"))
        self.project_label.setStyleSheet("font-size: 14px;")
        title_layout.addWidget(title_label)
        title_layout.addWidget(self.project_label)
        
        # Add project type label (after project name)
        muted_header = AppStyle.get_secondary_text_color_css()
        self.project_type_label = QLabel("")
        self.project_type_label.setStyleSheet(
            f"font-size: 12px; color: {muted_header}; padding-left: 10px;"
        )
        title_layout.addWidget(self.project_type_label)

        # POT file selection, shown for projects with several
        self.pot_domain_label = QLabel(_("POT file:"))
        self.pot_domain_combo = QComboBox()
        self.pot_domain_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.pot_domain_combo.activated.connect(self._on_pot_domain_activated)
        self.pot_domain_label.hide()
        self.pot_domain_combo.hide()
        title_layout.addWidget(self.pot_domain_label)
        title_layout.addWidget(self.pot_domain_combo)
        
        # Add locales label (right-aligned)
        self.locales_label = QLabel("")
        self.locales_label.setStyleSheet("font-size: 14px;")
        self.locales_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        title_layout.addStretch()  # Add stretch before the locales label to push it right
        title_layout.addWidget(self.locales_label)

        times_row = QHBoxLayout()
        times_row.addWidget(QLabel(_("Latest file change:")))
        self.latest_translation_file_time_label = QLabel("--")
        self.latest_translation_file_time_label.setStyleSheet(
            f"font-size: 12px; color: {muted_header};"
        )
        times_row.addWidget(self.latest_translation_file_time_label)
        times_row.addSpacing(24)
        times_row.addWidget(QLabel(_("Last sync:")))
        self.last_user_sync_time_label = QLabel("--")
        self.last_user_sync_time_label.setStyleSheet(
            f"font-size: 12px; color: {muted_header};"
        )
        times_row.addWidget(self.last_user_sync_time_label)
        times_row.addStretch()

        # Project selection buttons in a horizontal layout
        button_layout = QHBoxLayout()
        select_project_btn = QPushButton(_("Select Project"))
        select_project_btn.clicked.connect(self.show_project_selector)

        # Add modify project settings button
        self.modify_project_btn = QPushButton(_("Modify Project Settings"))
        self.modify_project_btn.clicked.connect(self.show_project_setup)
        self.modify_project_btn.setEnabled(False)  # Disabled by default until a project is selected

        button_layout.addWidget(select_project_btn)
        button_layout.addWidget(self.modify_project_btn)

        project_layout.addLayout(title_layout)
        project_layout.addLayout(times_row)
        project_layout.addLayout(button_layout)
        layout.addWidget(project_frame)

        # Stats widget
        self.stats_widget = StatsWidget()
        layout.addWidget(self.stats_widget)

        # Tab widget for different views
        self.tab_widget = QTabWidget()
        layout.addWidget(self.tab_widget)

        # Status tab
        status_tab = QWidget()
        status_layout = QVBoxLayout(status_tab)

        # Status text area
        self.status_text = QTextEdit()
        self.status_text.setReadOnly(True)
        status_layout.addWidget(self.status_text)

        # Action buttons - split into two rows
        button_layout = QVBoxLayout()
        
        # First row of buttons
        first_row_layout = QHBoxLayout()
        self.check_status_btn = QPushButton(_("Check Status"))
        self.write_default_btn = QPushButton(_("Write Default Locale"))
        self.show_all_btn = QPushButton(_("Show All Translations"))
        self.show_outstanding_btn = QPushButton(_("Show Outstanding Items"))
        self.quality_review_btn = QPushButton(_("Translation Quality Review"))
        self.quality_exclusions_btn = QPushButton(_("Heuristic Exclusions"))
        self.find_untranslated_btn = QPushButton(_("Find Untranslated"))

        self.check_status_btn.clicked.connect(lambda: self.run_translation_task())
        self.write_default_btn.clicked.connect(self.write_default_locale)
        self.show_all_btn.clicked.connect(self.show_all_translations)
        self.show_outstanding_btn.clicked.connect(self.show_outstanding_items)
        self.quality_review_btn.clicked.connect(self.show_translation_quality_review)
        self.quality_exclusions_btn.clicked.connect(self.show_quality_exclusions)
        self.find_untranslated_btn.clicked.connect(self.find_untranslated_strings)

        first_row_layout.addWidget(self.check_status_btn)
        first_row_layout.addWidget(self.write_default_btn)
        first_row_layout.addWidget(self.show_all_btn)
        first_row_layout.addWidget(self.show_outstanding_btn)
        first_row_layout.addWidget(self.quality_review_btn)
        first_row_layout.addWidget(self.quality_exclusions_btn)
        first_row_layout.addWidget(self.find_untranslated_btn)

        # Second row of buttons
        second_row_layout = QHBoxLayout()
        self.bulk_pot_btn = QPushButton(_("Bulk Project Status"))
        self.cross_project_btn = QPushButton(_("Cross-Project Analysis"))
        self.chat_btn = QPushButton(_("Translation Chat"))
        self.generate_pot_btn = QPushButton(_("Sync Base Translations"))
        self.update_po_btn = QPushButton(_("Update Translation Files"))
        self.create_mo_btn = QPushButton(_("Compile Translations"))

        self.bulk_pot_btn.clicked.connect(self.show_bulk_pot_analysis)
        self.cross_project_btn.clicked.connect(self.show_cross_project_analysis)
        self.chat_btn.clicked.connect(self.show_translation_chat)
        self.generate_pot_btn.clicked.connect(self.generate_base_file)
        self.update_po_btn.clicked.connect(lambda: self.run_translation_task(TranslationAction.WRITE_PO_FILES))
        self.create_mo_btn.clicked.connect(lambda: self.run_translation_task(TranslationAction.WRITE_MO_FILES))

        second_row_layout.addWidget(self.bulk_pot_btn)
        second_row_layout.addWidget(self.cross_project_btn)
        second_row_layout.addWidget(self.chat_btn)
        second_row_layout.addWidget(self.generate_pot_btn)
        second_row_layout.addWidget(self.update_po_btn)
        second_row_layout.addWidget(self.create_mo_btn)

        # Add both rows to the main button layout
        button_layout.addLayout(first_row_layout)
        button_layout.addLayout(second_row_layout)
        status_layout.addLayout(button_layout)

        self.tab_widget.addTab(status_tab, _("Status"))

        # Update button states after all buttons are created
        self.update_button_states()

        # Restore main window position/size from app_info_cache (same display as last run)
        self.restore_window_geometry()

        self.update_project_time_display()

        # Load last project if available
        self.load_last_project()

    def update_window_title(self, project_name=None):
        """Update the window title with the project name if provided."""
        title = _("i18n Translation Manager")
        if project_name and project_name.strip() != "":
            self.setWindowTitle(f"{title} - {project_name}")
        else:
            self.setWindowTitle(title)

    def load_last_project(self):
        """Load the last selected project if it exists."""
        last_project = self.settings_manager.load_last_project()
        if last_project:
            self.current_project = last_project
            project_name = os.path.basename(last_project)
            self.project_label.setText(project_name)
            self.update_window_title(project_name)
            self.update_project_type_display()
            self.update_button_states()

            # Keep recent_projects in sync (handle_project_selection does this; auto-load did not)
            self.settings_manager.save_last_project(last_project)

            self._last_latest_translation_file_mtime = None
            self.update_project_time_display()

            # Clear previous status
            self.status_text.clear()
            self.status_text.append(_("Loading project: {0}").format(last_project))
            self._status_log_from_project_load = True

            # Run status check
            self.run_translation_task()

    def show_project_selector(self):
        """Show the project selection dialog."""
        recent_projects = self.settings_manager.load_recent_projects()

        if recent_projects:
            dialog = RecentProjectsDialog(recent_projects, self)
            dialog.project_selected.connect(self.handle_project_selection)
            dialog.project_removed.connect(self.handle_project_removal)
            dialog.exec()
        else:
            # If no recent projects, show directory picker directly
            self.select_project()

    def handle_project_selection(self, directory):
        """Handle project selection from either recent projects or directory picker."""
        self.current_project = directory
        if self.quality_review_window:
            # Its proposals belong to the former project.
            self.quality_review_window.set_project_path(directory)
        project_name = os.path.basename(directory)
        self.project_label.setText(project_name)
        self.update_window_title(project_name)
        self.update_button_states()

        # Detect and save project type if not already saved
        saved_project_type = self.settings_manager.get_project_type(directory)
        if not saved_project_type:
            detected_type = ProjectDetector.detect_project_type(directory)
            if detected_type:
                self.settings_manager.save_project_type(directory, detected_type.value)
                logger.info(_("Detected and saved project type: {0} for {1}").format(
                    detected_type.value,
                    directory,
                ))
            else:
                # Default to Python if detection fails
                self.settings_manager.save_project_type(directory, "python")
                logger.warning(_("Could not detect project type for {0}, defaulting to Python").format(
                    directory,
                ))
        
        # Update project type display
        self.update_project_type_display()

        # Save the selected project
        self.settings_manager.save_last_project(directory)

        self._last_latest_translation_file_mtime = None
        self.update_project_time_display()

        # Clear previous status
        self.status_text.clear()
        self.status_text.append(_("Loading project: {0}").format(directory))
        self._status_log_from_project_load = True

        # Update i18n_manager with new directory if it exists
        if self.i18n_manager:
            self.i18n_manager.set_directory(directory)
        self.update_pot_domain_display()

        # Run status check
        self.run_translation_task()

    def select_project(self):
        """Show directory picker for project selection."""
        directory = QFileDialog.getExistingDirectory(
            self,
            _("Select Project Directory"),
            "",
            QFileDialog.Option.ShowDirsOnly
        )
        if directory:
            self.handle_project_selection(directory)

    def update_project_type_display(self):
        """Update the project type label based on the current project."""
        if not self.current_project:
            self.project_type_label.setText("")
            return
        
        project_type = self.settings_manager.get_project_type_as_type(self.current_project)
        if project_type:
            type_display = project_type.get_display_name()
            self.project_type_label.setText(f"({type_display})")
        else:
            self.project_type_label.setText("")
    
    def update_pot_domain_display(self):
        """Fill the POT file selection; it is hidden unless there is a choice."""
        domains = list(self.i18n_manager.list_pot_domains()) if self.i18n_manager else []
        self.pot_domain_combo.clear()
        for domain in domains:
            self.pot_domain_combo.addItem(f"{domain}.pot", domain)
        if domains:
            self.pot_domain_combo.setCurrentIndex(self.pot_domain_combo.findData(self.i18n_manager.get_pot_domain()))
        self.pot_domain_label.setVisible(len(domains) > 1)
        self.pot_domain_combo.setVisible(len(domains) > 1)

    def _on_pot_domain_activated(self, index: int):
        """Load the catalog of the POT file the user chose."""
        domain = self.pot_domain_combo.itemData(index)
        if not self.i18n_manager or self._task_running or domain == self.i18n_manager.get_pot_domain():
            return
        if not self._leave_current_catalog():
            self.update_pot_domain_display()
            return
        try:
            self.i18n_manager.set_pot_domain(domain)
        except ValueError:
            # The file was removed after the selection was filled.
            QMessageBox.warning(self, _("Error"), _("POT file not found: {0}").format(f"{domain}.pot"))
            self.update_pot_domain_display()
            return
        self.settings_manager.save_project_setting(self.current_project, POT_DOMAIN_SETTING, domain)
        if self.quality_review_window:
            # Its proposals belong to the former catalog; a change of project drops them.
            self.quality_review_window.set_project_path(None)
            self.quality_review_window.set_project_path(self.current_project)
        self._last_latest_translation_file_mtime = None
        self.update_project_time_display()
        self.status_text.append("\n" + _("Loading POT file: {0}").format(f"{domain}.pot"))
        self.run_translation_task()

    def _leave_current_catalog(self) -> bool:
        """Close the editor windows and drop unwritten changes; returns False if the user objects.

        Changes are held by key, so they could otherwise reach the same text of the next catalog.
        """
        all_window = self.all_translations_window
        unwritten = bool(self.pending_updates or self.pending_deletions) or bool(
            all_window and all_window.isVisible() and all_window._has_unsaved_changes()
        )
        if unwritten:
            reply = QMessageBox.question(
                self,
                _("Unsaved Changes"),
                _("Changes that have not been written to the translation files yet will be lost. Continue?"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return False
        if self.outstanding_window and self.outstanding_window.isVisible():
            # It asks about its own unsaved edits, and stays open if they are to be saved first.
            self.outstanding_window.close()
            if self.outstanding_window.isVisible():
                return False
        if all_window and all_window.isVisible():
            all_window.close()
        self.update_timer.stop()
        self.pending_updates.clear()
        self.pending_deletions.clear()
        return True

    def update_button_states(self):
        has_project = self.current_project is not None
        has_translations = self.i18n_manager is not None and self.i18n_manager.translations is not None
        is_running = self._task_running
        
        # Get project type to determine if compilation is relevant
        project_type = None
        if has_project:
            project_type = self.settings_manager.get_project_type_as_type(self.current_project)
        
        # Compile Translations button - only enabled for Python projects (MO files are gettext-specific)
        compile_enabled = has_project and project_type == ProjectType.PYTHON and not is_running
        self.create_mo_btn.setEnabled(compile_enabled)
        
        if not compile_enabled and has_project and project_type:
            # Set tooltip explaining why it's disabled
            project_type_display = project_type.get_display_name()
            self.create_mo_btn.setToolTip(
                _("Translation file compilation is not relevant for {} projects. "
                  "{} projects use source translation files directly without a compilation step.").format(
                    project_type_display, project_type_display
                )
            )
        else:
            # Clear tooltip for enabled state
            self.create_mo_btn.setToolTip("")
        
        self.check_status_btn.setEnabled(has_project and not is_running)
        self.update_po_btn.setEnabled(has_project and not is_running)
        self.show_outstanding_btn.setEnabled(has_project and has_translations and not is_running)
        self.quality_review_btn.setEnabled(has_project and has_translations and not is_running)
        self.quality_exclusions_btn.setEnabled(has_project and not is_running)
        self.show_all_btn.setEnabled(has_project and has_translations and not is_running)
        self.write_default_btn.setEnabled(has_project and has_translations and not is_running)
        self.generate_pot_btn.setEnabled(has_project and has_translations and not is_running)
        self.find_untranslated_btn.setEnabled(has_project and has_translations and not is_running)
        self.cross_project_btn.setEnabled(has_project and not is_running)
        self.chat_btn.setEnabled(not is_running)
        self.bulk_pot_btn.setEnabled(not is_running)  # Cross-project actions can race with active loads
        self.modify_project_btn.setEnabled(has_project and not is_running)
        self.pot_domain_combo.setEnabled(has_project and not is_running)

    def _set_task_running(self, running: bool):
        self._task_running = running
        self.update_button_states()

    def _show_task_progress_dialog(self, action: TranslationAction):
        if self._task_progress_dialog:
            self._task_progress_dialog.close()
            self._task_progress_dialog.deleteLater()
            self._task_progress_dialog = None

        messages = {
            TranslationAction.CHECK_STATUS: _("Loading translation project..."),
            TranslationAction.WRITE_PO_FILES: _("Updating translation files..."),
            TranslationAction.WRITE_MO_FILES: _("Compiling translation files..."),
            TranslationAction.GENERATE_POT: _("Syncing base translation files..."),
            TranslationAction.QUALITY_REVIEW: _("Running quality review..."),
        }
        dialog = QProgressDialog(messages.get(action, _("Running translation task...")), "", 0, 0, self)
        dialog.setWindowTitle(_("Please wait"))
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.setMinimumDuration(0)
        dialog.setAutoClose(False)
        dialog.setAutoReset(False)
        dialog.setCancelButton(None)
        dialog.show()
        self._task_progress_dialog = dialog

    def _hide_task_progress_dialog(self):
        if not self._task_progress_dialog:
            return
        self._task_progress_dialog.close()
        self._task_progress_dialog.deleteLater()
        self._task_progress_dialog = None

    def run_translation_task(self, action: TranslationAction = TranslationAction.CHECK_STATUS):
        """Run a translation task with the specified action.
        
        Args:
            action (TranslationAction): The action to perform. Defaults to CHECK_STATUS.
        """
        if not self.current_project:
            logger.warning(_("No project selected, cannot run translation task"))
            QMessageBox.warning(self, _("Error"), _("Please select a project first"))
            return

        if self._task_running:
            logger.debug("Ignoring translation task request because one is already running")
            return
            
        # Get intro details from config
        intro_details = self.settings_manager.get_intro_details()

        # Create I18NManager if needed
        if not self.i18n_manager:
            self.i18n_manager = I18NManager(self.current_project, intro_details=intro_details, settings_manager=self.settings_manager)

        if action == TranslationAction.WRITE_PO_FILES and not self._confirm_write(self.pending_updates):
            return

        logger.debug(f"Starting translation task with action: {action.name}, modified locales: {self.pending_updates.keys()}")
        self.stats_widget.set_loading_state()
        self._show_task_progress_dialog(action)
        self._set_task_running(True)
        
        self.worker = TranslationWorker(
            self.current_project, 
            action, 
            pending_updates=self.pending_updates.copy(),
            pending_deletions=self.pending_deletions.copy(),
            intro_details=intro_details,
            manager=self.i18n_manager
        )
        
        self.worker.finished.connect(self.handle_task_finished)
        self.worker.output.connect(self.update_status)
        self.worker.stats_updated.connect(self.update_stats)
        self.worker.translations_ready.connect(self.handle_translations_ready)
        self.worker.start()
        
    def _confirm_write(self, locales) -> bool:
        """Ask before a write to files with plural forms; returns whether to go on.

        Consent is recorded on the manager and has to be withdrawn once the write is done.
        An empty ``locales`` means all of them.
        """
        try:
            plural_files = self.i18n_manager.find_plural_entries(set(locales) or None)
        except OSError as e:
            # Go on without consent: the manager checks again and reports the unreadable file.
            logger.warning(_("Could not check translation files for plural forms: {0}").format(e))
            return True
        if not plural_files:
            return True
        if not confirm_plural_loss(self, plural_files):
            self.status_text.append("\n" + _(
                "Nothing was written. Your changes are kept in memory until the project is reloaded."
            ))
            return False
        self.i18n_manager.set_plural_loss_allowed(True)
        return True

    def handle_task_finished(self, results: TranslationManagerResults):
        """Handle completion of a translation task."""
        logger.debug(f"Translation task finished - action: {results.action.name}, success: {results.action_successful}")
        try:
            # Clear modified locales after task is complete, except those that wait for the timer
            if not self.update_timer.isActive():
                self.pending_updates.clear()

            if not results.action_successful:
                logger.warning(_("Translation task completed with errors: {0}").format(
                    results.error_message,
                ))
                QMessageBox.warning(
                    self,
                    _("Warning"),
                    _("Task completed with warnings or errors:\n\n{0}").format(
                        results.error_message,
                    ),
                )

                # TODO maybe implement this with other condition: if not self.needs_project_setup()            
                # # If this was a status check and it failed, remove the project from recent projects
                # if results.action == TranslationAction.CHECK_STATUS:
                #     logger.warning(f"Status check failed for project {self.current_project}, removing from recent projects")
                #     self.handle_project_removal(self.current_project)

            # Use worker results directly; avoid re-running manage_translations on UI thread.
            if self.needs_project_setup(results):
                logger.debug("Project needs setup, showing setup window")
                self.show_project_setup()
                return

            # Handle translation results
            self.handle_translation_results(results)

            if results.project_rule_errors:
                self.status_text.append("\n" + _(
                    "The rules file has errors. Only its valid parts were used:\n{0}"
                ).format("\n".join(results.project_rule_errors)))

            # If outstanding window is open, refresh it from the latest validation state.
            if (self.outstanding_window and self.outstanding_window.isVisible() and
                    self.i18n_manager and self.i18n_manager.translations and self.locales):
                self.outstanding_window.load_data(
                    self.i18n_manager.translations,
                    self.locales,
                    skip_duplicate_prompt=True,
                )
        finally:
            if self.i18n_manager:
                self.i18n_manager.set_plural_loss_allowed(False)
            self._hide_task_progress_dialog()
            self._set_task_running(False)

    def handle_translations_ready(self, translations, locales):
        """Handle when translations are ready to be displayed."""
        logger.debug(f"Translations ready - count: {len(translations)}, locales: {locales}")
        self.locales = locales
        self.update_pot_domain_display()
        self.update_button_states()
        
        # Update locales label
        if locales:
            self.locales_label.setText(", ".join(sorted(locales)))
        else:
            self.locales_label.setText("")

        # Add a success message if this was an automatic check
        if self._status_log_from_project_load:
            self.status_text.append("\n" + _("Project loaded successfully!"))
            self.status_text.append(
                _("Found {0} translations in {1} locales.").format(
                    len(translations),
                    len(locales),
                )
            )

    def update_status(self, text):
        self.status_text.append(text)

    def update_stats(self, results: TranslationManagerResults):
        """Update the statistics display."""
        self.stats_widget.update_stats(results)
        self.update_project_time_display(results)

    def _format_display_time(self, dt: Optional[datetime]) -> str:
        if dt is None:
            return "--"
        return dt.strftime("%Y-%m-%d %H:%M:%S")

    def update_project_time_display(self, results: Optional[TranslationManagerResults] = None):
        """Show latest translation file mtime (after CHECK_STATUS) and last user sync from settings."""
        if not self.current_project:
            self.latest_translation_file_time_label.setText("--")
            self.last_user_sync_time_label.setText("--")
            return
        if results is not None and results.action == TranslationAction.CHECK_STATUS:
            self._last_latest_translation_file_mtime = results.latest_translation_file_mtime
        self.latest_translation_file_time_label.setText(
            self._format_display_time(self._last_latest_translation_file_mtime)
        )
        sync = self.settings_manager.get_project_last_user_sync_time(self.current_project)
        self.last_user_sync_time_label.setText(self._format_display_time(sync))

    def show_outstanding_items(self):
        """Show the outstanding items window."""
        if not self.i18n_manager or not self.i18n_manager.translations or not self.locales:
            QMessageBox.warning(self, _("Error"), _("No translation data available"))
            return

        if not self.outstanding_window:
            self.outstanding_window = OutstandingItemsWindow(self, project_path=self.current_project)
            self.outstanding_window.translation_updated.connect(self.handle_translation_update)
            self.outstanding_window.translation_group_deleted.connect(self.handle_translation_group_delete)

        # Update project path and properties before loading data
        self.outstanding_window.project_path = self.current_project
        self.outstanding_window.setup_properties()
        has_items = self.outstanding_window.load_data(self.i18n_manager.translations, self.locales)
        
        # Only open the window if there are items to display
        if has_items:
            self.outstanding_window.show()
            self.outstanding_window.raise_()
            self.outstanding_window.activateWindow()

        # The timer will handle running the translation task when needed

    def show_translation_quality_review(self):
        """Open advisory checks, custom rules, and LLM review (shell for upcoming features)."""
        if not self.i18n_manager or not self.i18n_manager.translations or not self.locales:
            QMessageBox.warning(self, _("Error"), _("No translation data available"))
            return

        if not self.quality_review_window:
            self.quality_review_window = TranslationQualityReviewWindow(
                self,
                project_path=self.current_project,
                settings_manager=self.settings_manager,
                i18n_manager=self.i18n_manager,
            )
            self.quality_review_window.navigate_to_all_translations_requested.connect(
                self.navigate_to_all_translations_key
            )
            self.quality_review_window.translation_updated.connect(self.handle_translation_update)
        self.quality_review_window.set_project_path(self.current_project)
        self.quality_review_window.set_i18n_manager(self.i18n_manager)
        self.quality_review_window.refresh_placeholder_lists()
        self.quality_review_window.show()
        self.quality_review_window.raise_()
        self.quality_review_window.activateWindow()

    def show_quality_exclusions(self):
        if not self.current_project:
            QMessageBox.warning(self, _("Error"), _("Please select a project first"))
            return
        dialog = QualityReviewExclusionsDialog(
            project_path=self.current_project,
            settings_manager=self.settings_manager,
            parent=self,
        )
        dialog.settings_saved.connect(self._on_quality_exclusions_saved)
        dialog.exec()

    def _on_quality_exclusions_saved(self):
        if self.quality_review_window and self.quality_review_window.isVisible():
            self.quality_review_window.refresh_placeholder_lists()
        if (
            self.outstanding_window
            and self.outstanding_window.isVisible()
            and self.i18n_manager
            and self.i18n_manager.translations
            and self.locales
        ):
            self.outstanding_window.load_data(
                self.i18n_manager.translations,
                self.locales,
                skip_duplicate_prompt=True,
            )

    def handle_translation_update(self, locale, changes):
        """Handle batched translation updates from the outstanding items window.
        
        Args:
            locale (str): The locale code
            changes (list): List of (key, new_value) tuples for this locale (key is TranslationKey)
        """
        logger.debug(f"Handling translation updates for locale {locale} - {len(changes)} changes")
        
        # Before the catalog is changed, so that unsaved edits in that window can be told apart.
        if self.all_translations_window:
            self.all_translations_window.show_updated_texts(locale, changes)

        # Update the translations in memory
        missing_keys = []
        for key, new_value in changes:
            if key in self.i18n_manager.translations:
                logger.debug(f"Updating translation in memory for {key} in {locale}")
                self.i18n_manager.translations[key].add_translation(locale, new_value)
            else:
                missing_keys.append(key)
                logger.warning(f"Translation key {key} not found in translations dict")
        
        if missing_keys:
            logger.warning(f"Total {len(missing_keys)} keys were missing from translations dict: {missing_keys[:10]}{'...' if len(missing_keys) > 10 else ''}")
        
        # Add to pending updates
        self.pending_updates[locale] = changes
        
        # Reset the timer
        self.update_timer.start(1000)  # debounce time
        
    def process_batched_updates(self):
        """Process all pending translation updates in a single batch."""
        if not self.pending_updates and not self.pending_deletions:
            return

        if self._task_running:
            # Only one task runs at a time; a request made now would be ignored.
            self.update_timer.start(1000)
            return

        # Avoid callback churn/deadlock-like behavior while Outstanding window is visible.
        # Close now and let the user reopen manually if needed.
        if self.outstanding_window and self.outstanding_window.isVisible():
            self.outstanding_window.close()

        # Deletions affect all locale files, so force all locales into modified set.
        if self.pending_deletions and self.locales:
            for locale in self.locales:
                self.pending_updates.setdefault(locale, [])

        logger.debug(f"Processing batched updates for {len(self.pending_updates)} locales")
        logger.debug(f"Starting translation task for locales: {self.pending_updates.keys()}")
        self.run_translation_task(TranslationAction.WRITE_PO_FILES)
            
        # Clear pending updates
        self.pending_updates.clear()
        self.pending_deletions.clear()

    def handle_translation_group_delete(self, key):
        """Handle deletion of a translation group from editor windows."""
        if not self.i18n_manager or not self.i18n_manager.translations:
            return

        if key in self.i18n_manager.translations:
            del self.i18n_manager.translations[key]
            logger.debug(f"Deleted translation key from manager dict: {key}")
        else:
            logger.debug(f"Delete signal received for already-removed key: {key}")

        # Queue deletion for persistence, but do not trigger writes yet.
        # Writes should happen on explicit save/accept flows only.
        self.pending_deletions.add(key)
        self.i18n_manager.queue_deleted_keys([key])
        logger.debug(
            f"Queued deletion for persistence (waiting for save/accept). Pending deletions: {len(self.pending_deletions)}"
        )
        
    def _ensure_all_translations_window(self) -> AllTranslationsWindow:
        """Create and wire the All Translations window once; reuse it thereafter."""
        if not self.all_translations_window:
            self.all_translations_window = AllTranslationsWindow(
                self, project_path=self.current_project
            )
            self.all_translations_window.translation_updated.connect(self.handle_translation_update)
            self.all_translations_window.translation_group_deleted.connect(self.handle_translation_group_delete)
        return self.all_translations_window

    def _all_translations_window_is_synced(self, window: AllTranslationsWindow) -> bool:
        if not self.i18n_manager or not self.locales:
            return False
        if window.all_translations is None or window.all_locales is None:
            return False
        if window.all_translations is not self.i18n_manager.translations:
            return False
        return list(window.all_locales) == list(self.locales)

    def _ensure_all_translations_window_data(self) -> AllTranslationsWindow:
        """Load data only when cached window data is stale."""
        w = self._ensure_all_translations_window()
        if not self._all_translations_window_is_synced(w):
            w.load_data(self.i18n_manager.translations, self.locales)
        return w

    def show_all_translations(self):
        if not self.i18n_manager or not self.i18n_manager.translations or not self.locales:
            QMessageBox.warning(self, _("Error"), _("Please check status first to load translation data"))
            return

        w = self._ensure_all_translations_window_data()
        # NOTE if there are properties that need to be re-initialized, below method will need to be implemented
        # w.setup_properties()
        w.show()
        w.raise_()
        w.activateWindow()

    def navigate_to_all_translations_key(
        self, key: TranslationKey, locale: Optional[str] = None
    ) -> None:
        """Open All Translations (if needed), refresh data, and scroll to ``key`` / optional ``locale`` column."""
        if not self.i18n_manager or not self.i18n_manager.translations or not self.locales:
            QMessageBox.warning(self, _("Error"), _("Please check status first to load translation data"))
            return

        w = self._ensure_all_translations_window_data()
        loc = locale.strip() if locale else None
        if not w.navigate_to_translation_key(key, loc):
            QMessageBox.information(
                self,
                _("All Translations"),
                _("Could not find that translation key in the current catalog."),
            )
            return
        w.show()
        w.raise_()
        w.activateWindow()

    def handle_project_removal(self, project_path):
        """Handle removal of a project from recent projects."""
        self.settings_manager.remove_project(project_path)
        
        # If the removed project was the current project, clear it
        if self.current_project == project_path:
            self.current_project = None
            self.project_label.setText(_("No project selected"))
            self.locales_label.setText("")  # Clear locales label
            self.project_type_label.setText("")  # Clear project type label
            self.update_window_title()  # Reset window title
            self.update_button_states()
            # Clear stats and translations
            self.locales = None
            self.i18n_manager = None
            self.update_pot_domain_display()
            if self.quality_review_window:
                self.quality_review_window.set_project_path(None)
                self.quality_review_window.set_i18n_manager(None)
            self.stats_widget.clear_stats()
            # Clear status text
            self.status_text.clear()
            self._status_log_from_project_load = False
            self._last_latest_translation_file_mtime = None
            self.update_project_time_display()

    def _notify_source_drift(self, detail: str):
        """Tell the user this build no longer matches its source checkout, in a
        box that does not block the window. *detail* is already in the log."""
        box = QMessageBox(QMessageBox.Icon.Information, _("Build out of date"),
                          _("This build differs from its source checkout. Details are in the log."),
                          QMessageBox.StandardButton.Ok, self)
        box.setWindowModality(Qt.WindowModality.NonModal)
        box.show()
        self._source_drift_box = box

    def closeEvent(self, event):
        """Handle application closing."""
        # If there's a current project and it failed to load, remove it
        if self.current_project and not self.i18n_manager:
            self.handle_project_removal(self.current_project)
        super().closeEvent(event)

    def write_default_locale(self):
        """Write the PO file for the default locale."""
        if not self.i18n_manager or not self.i18n_manager.translations:
            QMessageBox.warning(self, _("Error"), _("No translation data available"))
            return
            
        try:
            # Use project-specific default locale if available, otherwise fall back to global
            default_locale = self.settings_manager.get_project_default_locale(self.current_project)
            if default_locale in self.locales:
                if not self._confirm_write([default_locale]):
                    return
                self.status_text.append("\n" + _("Writing translation file for default locale ({0})...").format(
                    default_locale,
                ))
                if self.i18n_manager.write_locale_po_file(default_locale):
                    self.status_text.append(_("Default locale translation file written successfully!"))
                else:
                    QMessageBox.warning(
                        self,
                        _("Error"),
                        _("Failed to write translation file for default locale ({0})").format(
                            default_locale,
                        ),
                    )
            else:
                QMessageBox.warning(
                    self,
                    _("Error"),
                    _("Default locale ({0}) not found in project").format(default_locale),
                )
        except Exception as e:
            logger.error(_("Failed to write default locale translation file: {0}").format(
                e,
            ))
            QMessageBox.critical(
                self,
                _("Error"),
                _("Failed to write default locale translation file: {0}").format(e),
            )
        finally:
            self.i18n_manager.set_plural_loss_allowed(False)

    def generate_base_file(self):
        """Refresh the base translation set (POT for Python, i18n-tasks for Ruby, etc.)."""
        if not self.current_project:
            QMessageBox.warning(self, _("Error"), _("Please select a project first"))
            return

        try:
            self.status_text.append("\n" + _("Updating base translation files..."))
            if self.i18n_manager and self.i18n_manager.generate_pot_file():
                self.settings_manager.set_project_last_user_sync_time(self.current_project, datetime.now())
                self.update_project_time_display()
                self.status_text.append(_("Base translation files updated successfully."))
                self.run_translation_task()
            else:
                detail = (
                    self.i18n_manager.get_last_generate_base_error()
                    if self.i18n_manager
                    else None
                )
                if detail:
                    QMessageBox.warning(self, _("Update failed"), detail)
                else:
                    QMessageBox.warning(
                        self, _("Error"), _("Failed to update base translation files.")
                    )
        except Exception as e:
            error_msg = f"{_('Failed to update base translation files.')}: {e}"
            logger.error(error_msg)
            QMessageBox.critical(self, _("Error"), error_msg)

    def find_untranslated_strings(self):
        """Find and display potential untranslated strings in the project."""
        if not self.i18n_manager:
            QMessageBox.warning(self, _("Error"), _("Please select a project first"))
            return
            
        try:
            self.status_text.append("\n" + _("Searching for untranslated strings..."))
            results = self.i18n_manager.find_translatable_strings()

            if not results:
                self.status_text.append(_("No untranslated strings found in UI components."))
                return

            self.status_text.append("\n" + _("Potential untranslated strings found:"))
            for file_path, strings in results.items():
                self.status_text.append("\n" + _("In {0}:").format(file_path))
                for string in strings:
                    self.status_text.append(f"  • {string}")

        except Exception as e:
            logger.error(_("Error finding untranslated strings: {0}").format(e))
            QMessageBox.critical(
                self,
                _("Error"),
                _("Error finding untranslated strings: {0}").format(e),
            )

    def needs_project_setup(self, results: Optional[TranslationManagerResults] = None):
        """Check if the project needs initial setup."""
        if results is not None:
            return results.needs_setup()

        if not self.i18n_manager:
            return False

        # Fallback path when no recent worker results are available.
        fallback_results = self.i18n_manager.manage_translations()
        return fallback_results.needs_setup()

    def show_project_setup(self):
        """Show the project setup window."""
        setup_window = SetupTranslationProjectWindow(self.current_project, self)
        setup_window.project_configured.connect(self.handle_project_setup_complete)
        setup_window.exec()
        
    def handle_project_setup_complete(self):
        """Handle completion of project setup."""
        logger.debug("Project setup completed, refreshing project type and running translation task")
        # Refresh UI/project-type dependent button state immediately after setup save.
        self.update_project_type_display()
        self.update_button_states()

        # Re-read project type from settings and recreate the concrete manager if needed.
        # This avoids stale in-memory manager type (e.g., Python) after changing setup to Ruby.
        if self.i18n_manager and self.current_project:
            self.i18n_manager.set_directory(self.current_project)

        self.run_translation_task()

    def show_cross_project_analysis(self):
        """Show the cross-project analysis window."""
        if not self.current_project:
            QMessageBox.warning(self, _("Error"), _("Please select a project first"))
            return
            
        # Check if we have recent projects to analyze against
        recent_projects = self.settings_manager.load_recent_projects()
        if len(recent_projects) < 2:
            QMessageBox.information(
                self, 
                _("No Projects to Analyze"), 
                _("You need at least 2 projects in your recent projects list to perform cross-project analysis.")
            )
            return
            
        # Show the analysis window
        analysis_window = CrossProjectAnalysisWindow(self)
        analysis_window.exec()

    def show_translation_chat(self):
        """Open the chat about the translations of the recent projects."""
        if not self.settings_manager.load_recent_projects():
            QMessageBox.information(
                self,
                _("No Projects to Analyze"),
                _("You need at least 1 project in your recent projects list to use the chat."),
            )
            return
        if not self.chat_window:
            self.chat_window = TranslationChatWindow(
                self, self.settings_manager, self._open_project_for_chat, self._open_review_proposals,
                self._unsaved_edits_for_chat,
            )
            self.chat_window.translation_updated.connect(self.handle_translation_update)
        self.chat_window.show()
        self.chat_window.raise_()
        self.chat_window.activateWindow()

    def _open_project_for_chat(self):
        """The current project with its catalog in memory."""
        manager = self.i18n_manager
        review = self.quality_review_window
        return OpenProject(
            self.current_project,
            manager if manager and manager.translations else None,
            self._task_running or bool(review and review.is_reading_catalog()),
        )

    def _unsaved_edits_for_chat(self) -> UnsavedEdits:
        """Edits in the editor windows that changes from the chat must not touch."""
        all_window, outstanding = self.all_translations_window, self.outstanding_window
        return UnsavedEdits(
            frozenset(all_window.unsaved_edits()) if all_window and all_window.isVisible() else frozenset(),
            bool(outstanding and outstanding.has_work_to_lose()),
        )

    def _open_review_proposals(self) -> list:
        """Open proposals of the last LLM review of the current project."""
        window = self.quality_review_window
        if not window or window.project_path != self.current_project:
            return []
        return window.open_proposals()

    def show_bulk_pot_analysis(self):
        """Show the bulk POT analysis window."""
        # Check if we have recent projects to analyze
        recent_projects = self.settings_manager.load_recent_projects()
        if not recent_projects:
            QMessageBox.information(
                self, 
                _("No Projects to Analyze"), 
                _("You need at least 1 project in your recent projects list to perform bulk POT analysis.")
            )
            return
            
        # Show the analysis window
        analysis_window = BulkPotAnalysisWindow(self)
        analysis_window.exec()

    def handle_translation_results(self, results):
        """Handle results from translation management operations."""
        if not results.action_successful:
            return
            
        # Show reminder if translation files were updated
        if results.po_files_updated:
            locales_str = ", ".join(results.updated_locales)
            QMessageBox.information(
                self,
                _("Compiled Files Need Update"),
                _("Translation files have been updated for the following locales:")
                + f"\n{locales_str}\n\n"
                + _("Remember to run Compile Translations to apply these changes.")
            )

def main():
    logger.info(describe())
    try:
        logger.info(_("Fault log: {0}").format(enable_fault_log()))
    except OSError as e:
        logger.error(_("Could not open the fault log: {0}").format(e))
    # Before the QApplication, so no Qt message goes to Qt's default handler.
    install_qt_message_handler()
    if "--smoke-test" in sys.argv[1:]:
        sys.exit(_smoke_test())
    app = QApplication(sys.argv)
    _icon_path = resource_path("assets", "icon.svg")
    if os.path.exists(_icon_path):
        app.setWindowIcon(QIcon(_icon_path))
    AppStyle.sync_theme_from_application(app)
    window = MainWindow()
    logger.info(_("Application started at {0}").format(
        datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
    ))
    window.show()
    # Not in the smoke test: it exits within seconds, which would cut a folder
    # removal short.
    start_build_maintenance(on_drift=window.source_drift.emit)
    sys.exit(app.exec())

def _smoke_test() -> int:
    """Run the smoke test in the environment isolated for it at the top of this file."""
    from utils.smoke_test import SCRATCH_DIR_ENV, is_isolated, run_smoke_test

    if not is_isolated():
        # Without the isolation the checks would write to the user's data dir.
        logger.error("--smoke-test needs the environment app.py sets up at import; start it through app.py")
        return 1
    return run_smoke_test(os.environ[SCRATCH_DIR_ENV], main_window_class=MainWindow)

if __name__ == "__main__":
    main()

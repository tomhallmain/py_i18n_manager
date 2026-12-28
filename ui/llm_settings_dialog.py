"""Dialog for configuring LLM translation settings: the LLM server, prompt templates (one per
mode), the translation mode itself, per-mode models, and CJK response filtering."""

import threading
from typing import Optional

from PyQt6.QtWidgets import (QVBoxLayout, QHBoxLayout, QPushButton,
                            QLabel, QTextEdit, QFrame, QCheckBox,
                            QMessageBox, QGroupBox, QScrollArea, QWidget, QSpinBox,
                            QRadioButton, QButtonGroup, QLineEdit, QComboBox, QFormLayout,
                            QCompleter)
from PyQt6.QtCore import QObject, Qt, pyqtSignal
from PyQt6.QtGui import QFont

from i18n.catalog_survey import MIN_TRANSLATIONS
from i18n.prompt_context import format_context_for_prompt
from i18n.source_excerpts import MAX_EXCERPTS, MAX_STATEMENT_LINES
from i18n.translation_examples import MAX_EXAMPLES
from lib.llm import LLMClient, LLMResponseException, LLMSettings
from lib.llm.settings import (
    AUTO,
    BACKEND_ANTHROPIC,
    BACKEND_OLLAMA,
    BACKEND_OPENAI_COMPATIBLE,
    normalize_tri_state,
)
from lib.multi_display import SmartDialog
from utils.globals import LLMTranslationMode, SourceExcerptMode
from utils.llm_config import (
    DEFAULT_SERVER_CONFIG,
    default_base_url,
    llm_server_config,
    save_llm_server_config,
)
from utils.logging_setup import get_logger
from utils.settings_manager import SettingsManager
from utils.translations import _

logger = get_logger("llm_settings_dialog")


class _ResultBridge(QObject):
    """Carries a worker thread's result to the GUI thread."""

    posted = pyqtSignal(object)


class LLMSettingsDialog(SmartDialog):
    """Dialog for editing LLM translation settings.

    The prompt-template editor is mode-aware: "one locale at a time" and "all locales per key"
    each have their own template (the latter must keep a locale-list variable, since its response
    is parsed as one JSON key per locale). Switching the mode radio swaps the editor's content;
    edits to whichever template isn't currently shown are buffered in memory and only written to
    settings on Save, so flipping the radio never discards unsaved changes.
    """

    settings_saved = pyqtSignal()  # Emitted when settings are saved

    def __init__(self, project_path=None, parent=None):
        """Initialize the LLM settings dialog.

        Args:
            project_path (str, optional): Path to the current project for project-specific overrides
            parent: Parent widget
        """
        super().__init__(
            parent=parent,
            position_parent=parent,
            title=_("LLM Translation Settings"),
            geometry="700x850",
            offset_x=50,
            offset_y=50,
        )
        self.project_path = project_path
        self.settings_manager = SettingsManager()
        self.setMinimumSize(600, 400)

        # In-memory buffers for the template not currently shown in the editor (see class
        # docstring). Populated for real in load_settings(); placeholder values here only matter
        # if something reads them before that.
        self._single_locale_template_text = ""
        self._multi_locale_template_text = ""
        self._editor_mode = LLMTranslationMode.PER_LOCALE
        # Suppresses the mode-radio toggle handler while we set radio state programmatically
        # (load/reset/clear-override), so it doesn't also try to swap the editor mid-update.
        self._loading_settings = False

        self.setup_ui()
        self.load_settings()
        self._fit_to_screen()

    def setup_ui(self):
        """Set up the dialog UI. The settings scroll; the buttons stay visible below them."""
        outer_layout = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        layout = QVBoxLayout(content)
        scroll.setWidget(content)
        outer_layout.addWidget(scroll, 1)

        # Info label
        info_label = QLabel(
            _("Configure the prompt templates used when translating with LLM.\n"
              "Use the variables below to customize how translation requests are formatted.")
        )
        info_label.setWordWrap(True)
        layout.addWidget(info_label)

        layout.addWidget(self._build_server_group())

        # Translation mode + model settings
        mode_group = QGroupBox(_("Translation Mode & Model"))
        mode_layout = QVBoxLayout(mode_group)

        mode_info = QLabel(
            _("Choose how \"Translate All (LLM)\" issues requests. Translating all locales for "
              "a key at once is much faster (far fewer requests), but needs a model that "
              "reliably returns structured JSON covering multiple locales in one response - "
              "local models are often unreliable at this. Translating one locale at a time is "
              "slower but works better with small/local models. Each mode has its own prompt "
              "template, below.")
        )
        mode_info.setWordWrap(True)
        mode_layout.addWidget(mode_info)

        self.mode_button_group = QButtonGroup(self)
        self.per_locale_radio = QRadioButton(_("Translate one locale at a time (default)"))
        self.per_key_radio = QRadioButton(_("Translate all locales for a key at once"))
        self.mode_button_group.addButton(self.per_locale_radio)
        self.mode_button_group.addButton(self.per_key_radio)
        mode_layout.addWidget(self.per_locale_radio)
        mode_layout.addWidget(self.per_key_radio)
        self.per_locale_radio.toggled.connect(self._on_prompt_mode_radio_toggled)
        self.per_key_radio.toggled.connect(self._on_prompt_mode_radio_toggled)

        single_model_layout = QHBoxLayout()
        single_model_layout.addWidget(QLabel(_("Model (one locale at a time):")))
        self.single_model_edit = QLineEdit()
        self.single_model_edit.setPlaceholderText(SettingsManager.DEFAULT_LLM_MODEL)
        single_model_layout.addWidget(self.single_model_edit)
        mode_layout.addLayout(single_model_layout)

        multi_model_layout = QHBoxLayout()
        multi_model_layout.addWidget(QLabel(_("Model (all locales per key):")))
        self.multi_model_edit = QLineEdit()
        self.multi_model_edit.setPlaceholderText(SettingsManager.DEFAULT_LLM_MODEL_MULTI_LOCALE)
        multi_model_layout.addWidget(self.multi_model_edit)
        mode_layout.addLayout(multi_model_layout)

        model_note = QLabel(
            _("Model names are the ones the LLM server lists; the default is {0}, Basalt's "
              "default model. Some hosted models require a paid subscription - if you see a "
              "\"403 Forbidden\" error, try a different model here.").format(
                SettingsManager.DEFAULT_LLM_MODEL,
            )
        )
        model_note.setWordWrap(True)
        model_note.setStyleSheet("color: gray;")
        mode_layout.addWidget(model_note)

        layout.addWidget(mode_group)

        # Variables reference section - contents depend on which template is currently shown
        # below (e.g. {target_locale} vs {target_locales}); see _rebuild_variable_labels().
        variables_group = QGroupBox(_("Available Variables"))
        variables_outer_layout = QVBoxLayout(variables_group)

        self.variables_list_layout = QVBoxLayout()
        variables_outer_layout.addLayout(self.variables_list_layout)

        # Note about escaping braces
        escape_note = QLabel(
            _("<i>Note: To include literal braces in the output, use double braces: {{{{ or }}}}</i>")
        )
        escape_note.setTextFormat(Qt.TextFormat.RichText)
        escape_note.setStyleSheet("color: gray;")
        variables_outer_layout.addWidget(escape_note)

        layout.addWidget(variables_group)

        # Prompt template editor section - title reflects which mode's template is shown;
        # see _update_template_group_title().
        self.template_group = QGroupBox(_("Prompt Template"))
        template_layout = QVBoxLayout(self.template_group)

        self.template_editor = QTextEdit()
        self.template_editor.setMinimumHeight(200)
        self.template_editor.setFont(QFont("Consolas", 10))
        self.template_editor.setPlaceholderText(_("Enter your prompt template here..."))
        self.template_editor.textChanged.connect(self.on_template_changed)
        template_layout.addWidget(self.template_editor)

        layout.addWidget(self.template_group)

        self.translation_examples_checkbox = QCheckBox(_("Send similar existing translations as examples"))
        self.translation_examples_checkbox.setToolTip(
            _("Up to {0} short translations that share words with the text help the model use the same "
              "terms. Mistakes in them can be repeated, so correct those first or switch this off.").format(
                MAX_EXAMPLES,
            )
        )
        layout.addWidget(self.translation_examples_checkbox)

        self.catalog_survey_checkbox = QCheckBox(
            _("Check terms and style of existing translations before \"Translate All\"")
        )
        self.catalog_survey_checkbox.setToolTip(
            _("One additional LLM request per language that already has at least {0} translations. The terms, "
              "form of address and habits it finds are sent along with the texts to translate.").format(
                MIN_TRANSLATIONS,
            )
        )
        layout.addWidget(self.catalog_survey_checkbox)

        layout.addWidget(self._build_source_excerpt_group())

        # CJK filtering settings
        cjk_group = QGroupBox(_("CJK Response Filtering"))
        cjk_layout = QVBoxLayout(cjk_group)

        cjk_info = QLabel(
            _("Reject LLM responses with high CJK character ratio for non-CJK target locales.\n"
              "CJK target locales always bypass this filter.")
        )
        cjk_info.setWordWrap(True)
        cjk_layout.addWidget(cjk_info)

        threshold_layout = QHBoxLayout()
        threshold_layout.addWidget(QLabel(_("Reject threshold:")))
        self.cjk_threshold_spinbox = QSpinBox()
        self.cjk_threshold_spinbox.setRange(0, 100)
        self.cjk_threshold_spinbox.setSuffix("%")
        self.cjk_threshold_spinbox.setToolTip(
            _("If CJK characters exceed this percentage, the response is rejected for non-CJK locales.")
        )
        threshold_layout.addWidget(self.cjk_threshold_spinbox)
        threshold_layout.addStretch()
        cjk_layout.addLayout(threshold_layout)
        layout.addWidget(cjk_group)

        # Preview section
        preview_group = QGroupBox(_("Preview (Example Output)"))
        preview_layout = QVBoxLayout(preview_group)

        self.preview_text = QTextEdit()
        self.preview_text.setReadOnly(True)
        self.preview_text.setMaximumHeight(150)
        self.preview_text.setFont(QFont("Consolas", 9))
        self.preview_text.setStyleSheet("background-color: #f5f5f5;")
        preview_layout.addWidget(self.preview_text)

        layout.addWidget(preview_group)

        # Project override checkbox
        if self.project_path:
            self.project_override_checkbox = QCheckBox(
                _("Save as project-specific override (only for this project)")
            )
            self.project_override_checkbox.setToolTip(
                _("If checked, these settings will only be used for the current project.\n"
                  "If unchecked, they will be saved as the global defaults for all projects.")
            )
            layout.addWidget(self.project_override_checkbox)
        else:
            self.project_override_checkbox = None

        # Buttons
        button_layout = QHBoxLayout()

        self.reset_btn = QPushButton(_("Reset to Default"))
        self.reset_btn.clicked.connect(self.reset_to_default)
        button_layout.addWidget(self.reset_btn)

        if self.project_path:
            self.clear_override_btn = QPushButton(_("Clear Project Override"))
            self.clear_override_btn.clicked.connect(self.clear_project_override)
            self.clear_override_btn.setToolTip(_("Remove project-specific settings and use global defaults"))
            button_layout.addWidget(self.clear_override_btn)

        button_layout.addStretch()

        self.save_btn = QPushButton(_("Save"))
        self.save_btn.clicked.connect(self.save_settings)
        button_layout.addWidget(self.save_btn)

        self.cancel_btn = QPushButton(_("Cancel"))
        self.cancel_btn.clicked.connect(self.reject)
        button_layout.addWidget(self.cancel_btn)

        outer_layout.addLayout(button_layout)

    def _build_source_excerpt_group(self) -> QGroupBox:
        group = QGroupBox(_("Source Code in LLM Requests"))
        group_layout = QVBoxLayout(group)
        info = QLabel(
            _("The code around a message shows the model what placeholders and short texts mean. At most "
              "{0} excerpts of up to {1} lines are sent per message, only from files inside the project.").format(
                MAX_EXCERPTS, MAX_STATEMENT_LINES,
            )
        )
        info.setWordWrap(True)
        group_layout.addWidget(info)

        self.source_excerpt_combo = QComboBox()
        for mode, label in (
            (SourceExcerptMode.LOCAL_ONLY, _("Send only to a server on this computer")),
            (SourceExcerptMode.ALWAYS, _("Always send, also to other computers")),
            (SourceExcerptMode.NEVER, _("Never send")),
        ):
            self.source_excerpt_combo.addItem(label, mode.value)
        self.source_excerpt_combo.setToolTip(
            _("A server on this computer can pass requests on to a hosted model. If the code must not "
              "leave this computer, choose to never send it.")
        )
        group_layout.addWidget(self.source_excerpt_combo)
        return group

    def _show_context_settings(self, project_path: Optional[str]):
        """Show what is sent along with a text: similar translations and source code."""
        self.translation_examples_checkbox.setChecked(
            self.settings_manager.get_llm_translation_examples_enabled(project_path)
        )
        self.catalog_survey_checkbox.setChecked(
            self.settings_manager.get_llm_catalog_survey_enabled(project_path)
        )
        mode = self.settings_manager.get_llm_source_excerpt_mode(project_path)
        self.source_excerpt_combo.setCurrentIndex(self.source_excerpt_combo.findData(mode.value))

    def _fit_to_screen(self):
        """Keep the dialog within the available height of its screen."""
        screen = self.screen()
        if screen is None:
            return
        available = screen.availableGeometry()
        # Room for the title bar, which availableGeometry() does not exclude.
        max_height = available.height() - 40
        if self.height() > max_height:
            self.resize(self.width(), max(self.minimumHeight(), max_height))
        if self.y() + self.height() > available.bottom():
            self.move(self.x(), max(available.top(), available.bottom() - self.height()))
    # --- LLM server ----------------------------------------------------------------------

    def _build_server_group(self) -> QGroupBox:
        """Backend, address and API key of the LLM server. Global: saved for all projects."""
        group = QGroupBox(_("LLM Server (all projects)"))
        form = QFormLayout(group)

        self.backend_combo = QComboBox()
        for backend, label in (
            (BACKEND_OPENAI_COMPATIBLE, _("OpenAI-compatible (Basalt, llama.cpp, LM Studio, vLLM)")),
            (BACKEND_OLLAMA, _("Ollama")),
            (BACKEND_ANTHROPIC, _("Anthropic")),
        ):
            self.backend_combo.addItem(label, backend)
        self.backend_combo.currentIndexChanged.connect(self._update_base_url_placeholder)
        form.addRow(_("Backend:"), self.backend_combo)

        self.base_url_edit = QLineEdit()
        self.base_url_edit.setToolTip(_("Leave empty to use the backend's default address."))
        form.addRow(_("Server URL:"), self.base_url_edit)

        self.api_key_edit = QLineEdit()
        self.api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key_edit.setToolTip(_("Needed for hosted APIs; local servers usually take none."))
        form.addRow(_("API key:"), self.api_key_edit)

        self.timeout_spinbox = QSpinBox()
        self.timeout_spinbox.setRange(10, 3600)
        self.timeout_spinbox.setSuffix(" s")
        self.timeout_spinbox.setToolTip(_("How long to wait for one response."))
        form.addRow(_("Timeout:"), self.timeout_spinbox)

        self.thinking_combo = QComboBox()
        for value, label in ((AUTO, _("Auto")), (True, _("Yes")), (False, _("No"))):
            self.thinking_combo.addItem(label, value)
        self.thinking_combo.setToolTip(
            _("Reasoning models get a longer minimum timeout. Auto decides by the model name.")
        )
        form.addRow(_("Model reasons before answering:"), self.thinking_combo)

        test_layout = QHBoxLayout()
        self.test_connection_btn = QPushButton(_("Test Connection"))
        self.test_connection_btn.clicked.connect(self._test_connection)
        test_layout.addWidget(self.test_connection_btn)
        self.test_connection_label = QLabel("")
        self.test_connection_label.setWordWrap(True)
        self.test_connection_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        test_layout.addWidget(self.test_connection_label, 1)
        form.addRow(test_layout)

        self._test_bridge = _ResultBridge(self)
        self._test_bridge.posted.connect(self._show_test_result)
        return group

    def _selected_backend(self) -> str:
        return self.backend_combo.currentData() or BACKEND_OPENAI_COMPATIBLE

    def _update_base_url_placeholder(self, *_args):
        self.base_url_edit.setPlaceholderText(default_base_url(self._selected_backend()))

    def _load_server_settings(self):
        server = llm_server_config()
        index = self.backend_combo.findData(server["backend"])
        self.backend_combo.setCurrentIndex(index if index >= 0 else 0)
        self._update_base_url_placeholder()
        self.base_url_edit.setText(server["base_url"] or "")
        self.api_key_edit.setText(server["api_key"] or "")
        try:
            timeout = int(float(server["timeout_seconds"]))
        except (TypeError, ValueError):
            timeout = DEFAULT_SERVER_CONFIG["timeout_seconds"]
        self.timeout_spinbox.setValue(timeout)
        try:
            thinking = normalize_tri_state(server["thinking_model"], "thinking_model")
        except ValueError:
            thinking = AUTO
        index = self.thinking_combo.findData(thinking)
        self.thinking_combo.setCurrentIndex(index if index >= 0 else 0)

    def _save_server_settings(self) -> bool:
        return save_llm_server_config(
            backend=self._selected_backend(),
            base_url=self.base_url_edit.text().strip(),
            api_key=self.api_key_edit.text().strip(),
            timeout_seconds=self.timeout_spinbox.value(),
            thinking_model=self.thinking_combo.currentData(),
        )

    def _test_connection(self):
        """Check the server in the fields (saved or not) on a worker thread and offer the
        models it lists as completions for the model fields."""
        try:
            settings = LLMSettings(
                backend=self._selected_backend(),
                base_url=self.base_url_edit.text().strip() or None,
                api_key=self.api_key_edit.text().strip(),
                state_key="config_test",
            )
        except ValueError as e:
            self.test_connection_label.setText(str(e))
            return
        self.test_connection_btn.setEnabled(False)
        self.test_connection_label.setText(_("Testing {0} ...").format(settings.resolved_base_url))
        bridge = self._test_bridge

        def work():
            result = {"url": settings.resolved_base_url}
            try:
                client = LLMClient(settings)
                result["health"] = client.health(use_cache=False)
                if result["health"].reachable:
                    try:
                        result["models"] = client.list_models()
                    except LLMResponseException as e:
                        result["models_error"] = str(e)
            except Exception as e:
                result["error"] = str(e)
            try:
                bridge.posted.emit(result)
            except RuntimeError:
                pass  # The dialog was closed meanwhile.

        threading.Thread(target=work, name="llm-connection-test", daemon=True).start()

    def _show_test_result(self, result: dict):
        self.test_connection_btn.setEnabled(True)
        if "error" in result:
            self.test_connection_label.setText(_("Test failed: {0}").format(result["error"]))
            return
        health = result["health"]
        if not health.reachable:
            self.test_connection_label.setText(_("Not reachable: {0}").format(health.detail))
            return
        lines = [_("Reachable, model loaded") if health.ready else _("Reachable, model not loaded yet")]
        models = result.get("models")
        if models is not None:
            lines.append(_("Models: {0}").format(", ".join(models) if models else _("(none listed)")))
            for edit in (self.single_model_edit, self.multi_model_edit):
                completer = QCompleter(models, edit)
                completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
                completer.setFilterMode(Qt.MatchFlag.MatchContains)
                edit.setCompleter(completer)
            unknown = [
                name for name in (self.single_model_edit.text().strip(), self.multi_model_edit.text().strip())
                if name and name not in models
            ]
            if unknown:
                lines.append(_("Not listed by this server: {0}").format(", ".join(dict.fromkeys(unknown))))
        elif "models_error" in result:
            lines.append(_("Could not list models: {0}").format(result["models_error"]))
        self.test_connection_label.setText("\n".join(lines))

    # --- Mode-aware template editor -------------------------------------------------------

    def _current_mode_selection(self) -> LLMTranslationMode:
        """The mode implied by the current radio selection (not necessarily saved yet)."""
        return (
            LLMTranslationMode.PER_KEY_ALL_LOCALES
            if self.per_key_radio.isChecked()
            else LLMTranslationMode.PER_LOCALE
        )

    def _capture_editor_into_buffer(self):
        """Save the editor's current text into the buffer for whichever mode it's showing."""
        text = self.template_editor.toPlainText()
        if self._editor_mode == LLMTranslationMode.PER_KEY_ALL_LOCALES:
            self._multi_locale_template_text = text
        else:
            self._single_locale_template_text = text

    def _load_buffer_into_editor(self, mode: LLMTranslationMode):
        """Populate the editor from the buffer for the given mode and update everything that
        depends on which template is currently shown (group title, variables list, preview)."""
        text = (
            self._multi_locale_template_text
            if mode == LLMTranslationMode.PER_KEY_ALL_LOCALES
            else self._single_locale_template_text
        )
        self._editor_mode = mode
        self.template_editor.setPlainText(text)
        self._update_template_group_title()
        self._rebuild_variable_labels(multi_locale=(mode == LLMTranslationMode.PER_KEY_ALL_LOCALES))
        self.update_preview()

    def _update_template_group_title(self):
        if self._editor_mode == LLMTranslationMode.PER_KEY_ALL_LOCALES:
            self.template_group.setTitle(_("Prompt Template (all locales per key mode)"))
        else:
            self.template_group.setTitle(_("Prompt Template (one locale at a time mode)"))

    def _rebuild_variable_labels(self, multi_locale: bool):
        """Replace the variables reference list with the set that applies to the currently
        shown template (e.g. {target_locale} vs {target_locales})."""
        while self.variables_list_layout.count():
            item = self.variables_list_layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.deleteLater()

        for var_info in SettingsManager.get_llm_prompt_variables(multi_locale=multi_locale):
            var_label = QLabel(f"<b>{var_info['name']}</b> - {var_info['description']}")
            var_label.setTextFormat(Qt.TextFormat.RichText)
            self.variables_list_layout.addWidget(var_label)

    def _on_prompt_mode_radio_toggled(self, checked):
        """Swap the editor between the two templates when the mode selection changes, without
        losing whichever one was being edited - each mode's edits are buffered in memory and
        only written to settings on Save."""
        if not checked or self._loading_settings:
            return
        self._capture_editor_into_buffer()
        self._load_buffer_into_editor(self._current_mode_selection())

    # --- Load / reset / clear --------------------------------------------------------------

    def load_settings(self):
        """Load current settings into the dialog."""
        self._loading_settings = True
        try:
            self._load_server_settings()
            self._single_locale_template_text = self.settings_manager.get_llm_prompt_template(self.project_path)
            self._multi_locale_template_text = self.settings_manager.get_llm_prompt_template_multi_locale(
                self.project_path
            )
            threshold = self.settings_manager.get_llm_cjk_reject_threshold_percentage(self.project_path)
            self.cjk_threshold_spinbox.setValue(threshold)
            self._show_context_settings(self.project_path)

            mode = self.settings_manager.get_llm_translation_mode(self.project_path)
            if mode == LLMTranslationMode.PER_KEY_ALL_LOCALES:
                self.per_key_radio.setChecked(True)
            else:
                self.per_locale_radio.setChecked(True)
            self._load_buffer_into_editor(mode)

            self.single_model_edit.setText(self.settings_manager.get_llm_model(self.project_path))
            self.multi_model_edit.setText(self.settings_manager.get_llm_model_multi_locale(self.project_path))

            # Set checkbox state if project path is set
            if self.project_path and self.project_override_checkbox:
                has_override = (
                    self.settings_manager.has_project_llm_prompt_template(self.project_path) or
                    self.settings_manager.has_project_llm_prompt_template_multi_locale(self.project_path) or
                    self.settings_manager.has_project_llm_cjk_reject_threshold(self.project_path) or
                    self.settings_manager.has_project_llm_translation_mode(self.project_path) or
                    self.settings_manager.has_project_llm_model(self.project_path) or
                    self.settings_manager.has_project_llm_model_multi_locale(self.project_path) or
                    self.settings_manager.has_project_llm_source_excerpt_mode(self.project_path) or
                    self.settings_manager.has_project_llm_translation_examples_enabled(self.project_path) or
                    self.settings_manager.has_project_llm_catalog_survey_enabled(self.project_path)
                )
                self.project_override_checkbox.setChecked(has_override)

                # Update clear override button state
                if hasattr(self, 'clear_override_btn'):
                    self.clear_override_btn.setEnabled(has_override)
        finally:
            self._loading_settings = False

    def on_template_changed(self):
        """Handle template text changes."""
        self.update_preview()

    def update_preview(self):
        """Update the preview with example values."""
        template = self.template_editor.toPlainText()

        # Example values for preview - covers variables from both templates so whichever one
        # is currently shown previews without an "unknown variable" error.
        example_values = {
            "source_locale": "en",
            "target_locale": "es",
            "target_locales": "es, fr, de",
            "source_text": "Welcome to our application",
            "context": format_context_for_prompt(
                "Translation key: views.home.welcome_message\nUsed in: app/views/home.py:42"
            ),
        }

        try:
            preview = template.format(**example_values)
            self.preview_text.setText(preview)
            self.preview_text.setStyleSheet("background-color: #f5f5f5;")
        except KeyError as e:
            self.preview_text.setText(_("Error: Unknown variable {0}").format(e))
            self.preview_text.setStyleSheet("background-color: #ffe0e0;")
        except Exception as e:
            self.preview_text.setText(_("Error: {0}").format(str(e)))
            self.preview_text.setStyleSheet("background-color: #ffe0e0;")

    def reset_to_default(self):
        """Reset the templates, mode, models, and CJK threshold to their defaults."""
        reply = QMessageBox.question(
            self,
            _("Reset to Default"),
            _("Are you sure you want to reset the prompt templates, translation mode, models, "
              "and CJK threshold to their defaults?"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )

        if reply == QMessageBox.StandardButton.Yes:
            self._loading_settings = True
            try:
                self._single_locale_template_text = SettingsManager.get_default_llm_prompt_template()
                self._multi_locale_template_text = SettingsManager.get_default_llm_prompt_template_multi_locale()
                self.cjk_threshold_spinbox.setValue(SettingsManager.DEFAULT_LLM_CJK_REJECT_THRESHOLD_PERCENTAGE)
                self.per_locale_radio.setChecked(True)
                self.single_model_edit.setText(SettingsManager.DEFAULT_LLM_MODEL)
                self.multi_model_edit.setText(SettingsManager.DEFAULT_LLM_MODEL_MULTI_LOCALE)
                self._load_buffer_into_editor(LLMTranslationMode.PER_LOCALE)
            finally:
                self._loading_settings = False

    def clear_project_override(self):
        """Clear the project-specific settings override."""
        if not self.project_path:
            return

        reply = QMessageBox.question(
            self,
            _("Clear Project Override"),
            _("Are you sure you want to remove the project-specific settings?\n"
              "The global defaults will be used instead."),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )

        if reply == QMessageBox.StandardButton.Yes:
            cleared = all([
                self.settings_manager.clear_project_llm_prompt_template(self.project_path),
                self.settings_manager.clear_project_llm_prompt_template_multi_locale(self.project_path),
                self.settings_manager.clear_project_llm_cjk_reject_threshold(self.project_path),
                self.settings_manager.clear_project_llm_translation_mode(self.project_path),
                self.settings_manager.clear_project_llm_model(self.project_path),
                self.settings_manager.clear_project_llm_model_multi_locale(self.project_path),
                self.settings_manager.clear_project_llm_source_excerpt_mode(self.project_path),
                self.settings_manager.clear_project_llm_translation_examples_enabled(self.project_path),
                self.settings_manager.clear_project_llm_catalog_survey_enabled(self.project_path),
            ])
            if cleared:
                self._loading_settings = True
                try:
                    self._single_locale_template_text = self.settings_manager.get_llm_prompt_template(None)
                    self._multi_locale_template_text = self.settings_manager.get_llm_prompt_template_multi_locale(None)
                    global_threshold = self.settings_manager.get_llm_cjk_reject_threshold_percentage(None)
                    self.cjk_threshold_spinbox.setValue(global_threshold)
                    self._show_context_settings(None)

                    global_mode = self.settings_manager.get_llm_translation_mode(None)
                    if global_mode == LLMTranslationMode.PER_KEY_ALL_LOCALES:
                        self.per_key_radio.setChecked(True)
                    else:
                        self.per_locale_radio.setChecked(True)
                    self.single_model_edit.setText(self.settings_manager.get_llm_model(None))
                    self.multi_model_edit.setText(self.settings_manager.get_llm_model_multi_locale(None))
                    self._load_buffer_into_editor(global_mode)
                finally:
                    self._loading_settings = False

                if self.project_override_checkbox:
                    self.project_override_checkbox.setChecked(False)

                if hasattr(self, 'clear_override_btn'):
                    self.clear_override_btn.setEnabled(False)

                QMessageBox.information(
                    self,
                    _("Success"),
                    _("Project override cleared. Using global defaults.")
                )
            else:
                QMessageBox.warning(
                    self,
                    _("Error"),
                    _("Failed to clear project override.")
                )

    def save_settings(self):
        """Save the current settings."""
        # Make sure whichever template is currently visible is captured before validating/saving.
        self._capture_editor_into_buffer()

        single_template = self._single_locale_template_text.strip()
        multi_template = self._multi_locale_template_text.strip()
        cjk_threshold = self.cjk_threshold_spinbox.value()
        mode = self._current_mode_selection()
        single_model = self.single_model_edit.text().strip() or SettingsManager.DEFAULT_LLM_MODEL
        multi_model = self.multi_model_edit.text().strip() or SettingsManager.DEFAULT_LLM_MODEL_MULTI_LOCALE

        if not single_template or not multi_template:
            QMessageBox.warning(
                self,
                _("Invalid Template"),
                _("Neither prompt template can be empty.")
            )
            return

        # Validate each template has its own required variables
        missing_notes = []
        single_missing = [v for v in ("{source_text}", "{target_locale}", "{context}") if v not in single_template]
        if single_missing:
            missing_notes.append(
                _("\"One locale at a time\" template is missing: {0}").format(", ".join(single_missing))
            )
        multi_missing = [v for v in ("{source_text}", "{target_locales}", "{context}") if v not in multi_template]
        if multi_missing:
            missing_notes.append(
                _("\"All locales per key\" template is missing: {0}").format(", ".join(multi_missing))
            )

        if missing_notes:
            reply = QMessageBox.warning(
                self,
                _("Missing Variables"),
                _("Some templates are missing recommended variables:\n\n{0}\n\n"
                  "This may cause translation issues. Save anyway?").format("\n".join(missing_notes)),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            )
            if reply != QMessageBox.StandardButton.Yes:
                return

        # Determine where to save
        save_to_project = (
            self.project_path and
            self.project_override_checkbox and
            self.project_override_checkbox.isChecked()
        )
        target_project_path = self.project_path if save_to_project else None

        success = all([
            self._save_server_settings(),
            self.settings_manager.save_llm_prompt_template(single_template, target_project_path),
            self.settings_manager.save_llm_prompt_template_multi_locale(multi_template, target_project_path),
            self.settings_manager.save_llm_cjk_reject_threshold_percentage(cjk_threshold, target_project_path),
            self.settings_manager.save_llm_translation_mode(mode, target_project_path),
            self.settings_manager.save_llm_model(single_model, target_project_path),
            self.settings_manager.save_llm_model_multi_locale(multi_model, target_project_path),
            self.settings_manager.save_llm_source_excerpt_mode(
                self.source_excerpt_combo.currentData(), target_project_path
            ),
            self.settings_manager.save_llm_translation_examples_enabled(
                self.translation_examples_checkbox.isChecked(), target_project_path
            ),
            self.settings_manager.save_llm_catalog_survey_enabled(
                self.catalog_survey_checkbox.isChecked(), target_project_path
            ),
        ])
        location = _("project") if save_to_project else _("global")

        if success:
            logger.info(_("LLM settings saved to {0} settings").format(
                location,
            ))
            self.settings_saved.emit()
            self.accept()
        else:
            QMessageBox.warning(
                self,
                _("Error"),
                _("Failed to save settings.")
            )

    def get_template(self) -> str:
        """Get the currently-displayed template text (whichever mode is currently selected).

        Returns:
            str: The current template
        """
        return self.template_editor.toPlainText()

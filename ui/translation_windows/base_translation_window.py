from __future__ import annotations

from typing import Any, Dict, Optional

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QAction, QBrush
from PyQt6.QtWidgets import QApplication, QTableWidget, QTableWidgetItem, QHeaderView, QMessageBox

from i18n.project_rules import ProjectRules
from i18n.prompt_context import build_prompt_context, build_rules_context, join_context
from i18n.source_excerpts import SourceExcerpts, source_root
from i18n.translation_checks import AnswerChecker
from i18n.translation_examples import TranslationExamples
from i18n.translation_group import TranslationGroup
from lib.checked_translation import check_answers
from lib.multi_display import SmartWindow
from lib.translation_service import TranslationService
from ui.app_style import AppStyle
from ui.frozen_table_widget import FrozenTableWidget
from utils.llm_config import source_excerpts_allowed
from utils.logging_setup import get_logger
from utils.settings_manager import SettingsManager
from utils.translations import _

logger = get_logger("base_translation_window")

# Item data of a machine translation with errors: its text, to tell if it has been edited since.
_MARKED_TEXT_ROLE = Qt.ItemDataRole.UserRole + 20
# Item data of a suggestion that is not accepted yet: its text, for the same reason.
_SUGGESTION_ROLE = Qt.ItemDataRole.UserRole + 21


def create_frozen_translation_table() -> FrozenTableWidget:
    """Shared frozen first-column table used by translation windows and quality review."""
    table = FrozenTableWidget()
    table.setColumnCount(0)
    table.setRowCount(0)
    table.setHorizontalScrollMode(QTableWidget.ScrollMode.ScrollPerPixel)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    table.horizontalHeader().setMinimumSectionSize(70)
    table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    return table


def create_source_excerpts(settings_manager, project_path: Optional[str], llm) -> Optional[SourceExcerpts]:
    """Reader for source code sent to ``llm``, subject to the project's setting."""
    if not project_path or not settings_manager:
        return None

    def is_allowed():
        mode = settings_manager.get_llm_source_excerpt_mode(project_path)
        return source_excerpts_allowed(mode, llm.model_name)

    return SourceExcerpts(source_root(project_path), is_allowed)


def configure_translation_table_column_widths(table: QTableWidget, num_locales: int) -> None:
    """Apply dynamic column max width rules (msgid column + locale columns)."""
    base_width = 160
    max_width = int(base_width * (1 - (num_locales - 1) * 0.02))
    max_width = max(90, min(max_width, base_width))
    table.horizontalHeader().setMaximumSectionSize(max_width)
    table.setColumnWidth(0, 100)
    if hasattr(table, "updateFrozenColumn"):
        table.updateFrozenColumn()


class BaseTranslationWindow(SmartWindow):
    """Base class for non-modal translation tool windows with shared table setup.

    Uses :class:`~lib.multi_display.SmartWindow` so multiple editors can stay open alongside
    the main window (unlike modal :class:`~lib.multi_display.SmartDialog`).
    """

    def __init__(
        self,
        parent=None,
        title=None,
        geometry="1100x750",
        offset_x=50,
        offset_y=50,
    ):
        super().__init__(
            persistent_parent=parent,
            position_parent=parent,
            title=title,
            geometry=geometry,
            offset_x=offset_x,
            offset_y=offset_y,
        )
        # Translations confirmed by the user, as (key, locale), until they are saved.
        self._confirmations: list[tuple[Any, str]] = []

    def setup_table(self):
        """Set up the common table configuration (first column frozen when scrolling)."""
        self.table = create_frozen_translation_table()
        return self.table
    
    def set_dynamic_column_widths(self, num_locales):
        """Set dynamic maximum width based on number of locales.
        
        Args:
            num_locales (int): Number of locales to display
        """
        configure_translation_table_column_widths(self.table, num_locales)

    def _with_table_updates_blocked(self, action, table: Optional[QTableWidget] = None) -> None:
        """Run ``action``, which changes many cells or rows, without repaints and row height updates.

        With ``ResizeToContents``, Qt measures every row again for each cell changed in a visible
        table, which blocks the window on a large catalog; suspending repaints does not prevent
        that. Setting the mode again at the end measures the rows once.

        ``table`` is one made by :func:`create_frozen_translation_table`; the default is ``self.table``.
        """
        if table is None:
            table = self.table
        frozen = getattr(table, "_frozen_table", None)
        row_header = table.verticalHeader()
        row_header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        table.setUpdatesEnabled(False)
        if frozen is not None:
            frozen.setUpdatesEnabled(False)
        try:
            action()
        finally:
            row_header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
            if frozen is not None:
                frozen.setUpdatesEnabled(True)
            table.setUpdatesEnabled(True)

    def get_key_from_row(self, row):
        """Get translation key object from first-column UserRole (fallback to text)."""
        item = self.table.item(row, 0)
        key = item.data(Qt.ItemDataRole.UserRole) if item else None
        if key is not None:
            return key
        return item.text() if item else ""

    def _translation_key_for_row(self, row: int) -> Any:
        """Key used for catalog lookups; subclasses may override (e.g. outstanding duplicates)."""
        return self.get_key_from_row(row)

    def _get_translations_catalog(self) -> Optional[Dict[Any, TranslationGroup]]:
        """In-memory ``TranslationKey`` → :class:`~i18n.translation_group.TranslationGroup`` map."""
        return None

    def _groups_for_key(self, key: Any) -> list[TranslationGroup]:
        """Groups that a translation of ``key`` is written to; ``key`` must be in the catalog."""
        return [self._get_translations_catalog()[key]]

    def _project_rules(self) -> ProjectRules:
        """The project's rules; every entry of a loaded catalog holds the same."""
        catalog = self._get_translations_catalog() or {}
        return next((group.project_rules for group in catalog.values()), ProjectRules())

    def _script_ignore_patterns(self) -> tuple[str, ...]:
        if not self.project_path:
            return ()
        return tuple(self.settings_manager.get_quality_review_script_ignore_patterns(self.project_path))

    def _create_translation_examples(self) -> TranslationExamples:
        """Search in a copy of the catalog for existing translations."""
        return TranslationExamples(
            self._get_translations_catalog(), self.default_locale, self._script_ignore_patterns()
        )

    def _answer_checker(self) -> AnswerChecker:
        return AnswerChecker(self.default_locale, self._project_rules(), self._script_ignore_patterns())

    @staticmethod
    def _create_answer_item(text: str, errors) -> QTableWidgetItem:
        """Cell with a machine translation, marked if it has errors."""
        item = QTableWidgetItem(text)
        if errors:
            colors = AppStyle.get_translation_highlight_colors()
            critical = any(error.check_id in ("unicode", "placeholders") for error in errors)
            item.setBackground(colors["critical" if critical else "style"])
            item.setToolTip("\n".join(error.description for error in errors))
            item.setData(_MARKED_TEXT_ROLE, text)
        return item

    @staticmethod
    def _create_suggestion_item(group: TranslationGroup, text: str) -> QTableWidgetItem:
        """Cell with the translation of the message's former version."""
        item = QTableWidgetItem(text)
        font = item.font()
        font.setItalic(True)
        item.setFont(font)
        item.setToolTip(_(
            "Suggestion, not saved: translation of a similar message that was removed. Edit it, or "
            "choose \"Confirm Translation\" in the context menu.\n\nEarlier text: {0}\nText now: {1}"
        ).format(group.former.key.msgid, group.key.msgid))
        item.setData(_SUGGESTION_ROLE, text)
        return item

    @staticmethod
    def _cell_text(item) -> str:
        """Text of a cell; empty for a suggestion that is neither accepted nor edited."""
        if item is None or item.data(_SUGGESTION_ROLE) == item.text():
            return ""
        return item.text()

    def _confirm_saving_marked_answers(self) -> bool:
        """Ask before saving machine translations with errors that nobody has edited."""
        items = [
            self.table.item(row, col)
            for row in range(self.table.rowCount()) if not self.table.isRowHidden(row)
            for col in range(1, self.table.columnCount())
        ]
        marked = [item for item in items if item and item.text() and item.data(_MARKED_TEXT_ROLE) == item.text()]
        if not marked:
            return True
        reply = QMessageBox.question(
            self,
            _("Translations With Errors"),
            _("{0} machine translation(s) are marked because of errors; the tooltip of a cell names them.\n\n"
              "Save anyway?").format(len(marked)),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return False
        for item in marked:
            item.setData(_MARKED_TEXT_ROLE, None)
        return True

    def _add_confirm_action(self, menu, item) -> None:
        """Offer to confirm the translation in ``item`` if it is a suggestion or marked as fuzzy, and not edited."""
        key = self.get_key_from_row(item.row())
        locale = self.table.horizontalHeaderItem(item.column()).text()
        group = (self._get_translations_catalog() or {}).get(key)
        if not group or not item.text().strip():
            return
        if self._cell_text(item) and not group.is_unconfirmed(locale, item.text()):
            return
        confirm = QAction(_("Confirm Translation"), self)
        confirm.setEnabled((key, locale) not in self._confirmations)
        confirm.triggered.connect(lambda: self.confirm_translation(item))
        menu.addAction(confirm)
        menu.addSeparator()

    def confirm_translation(self, item) -> None:
        """Accept a suggestion, or a translation marked as fuzzy; saving applies this."""
        if self._cell_text(item):
            locale = self.table.horizontalHeaderItem(item.column()).text()
            self._confirmations.append((self.get_key_from_row(item.row()), locale))
        else:
            item.setData(_SUGGESTION_ROLE, None)
            font = item.font()
            font.setItalic(False)
            item.setFont(font)
        item.setBackground(QBrush())
        item.setToolTip(_("Confirmed; applied when you save"))

    def _apply_confirmations(self) -> None:
        catalog = self._get_translations_catalog() or {}
        for key, locale in self._confirmations:
            if key in catalog:
                catalog[key].fuzzy_locales.discard(locale)
        self._confirmations.clear()

    def _create_source_excerpts(self, llm) -> Optional[SourceExcerpts]:
        return create_source_excerpts(self.settings_manager, self.project_path, llm)

    def setup_translation_service(self, project_path: Optional[str] = None) -> None:
        """Create :class:`~lib.translation_service.TranslationService` for Argos/LLM cell translation."""
        self.project_path = project_path
        if not hasattr(self, "settings_manager") or self.settings_manager is None:
            self.settings_manager = SettingsManager()
        self.default_locale = self.settings_manager.get_project_default_locale(self.project_path)
        prompt_template = self.settings_manager.get_llm_prompt_template(self.project_path)
        prompt_template_multi_locale = self.settings_manager.get_llm_prompt_template_multi_locale(
            self.project_path
        )
        cjk_reject = self.settings_manager.get_llm_cjk_reject_threshold_percentage(
            self.project_path
        )
        llm_model = self.settings_manager.get_llm_model(self.project_path)
        llm_model_multi_locale = self.settings_manager.get_llm_model_multi_locale(self.project_path)
        self.translation_service = TranslationService(
            default_locale=self.default_locale,
            prompt_template=prompt_template,
            prompt_template_multi_locale=prompt_template_multi_locale,
            cjk_reject_threshold_percentage=cjk_reject,
            project_path=self.project_path,
            llm_model=llm_model,
            llm_model_multi_locale=llm_model_multi_locale,
        )

    def reload_translation_service_settings(self) -> None:
        """Reload LLM prompts / CJK threshold / models on the active translation service."""
        if not getattr(self, "translation_service", None) or not getattr(
            self, "settings_manager", None
        ):
            return
        pt = self.settings_manager.get_llm_prompt_template(self.project_path)
        pt_multi = self.settings_manager.get_llm_prompt_template_multi_locale(self.project_path)
        cjk = self.settings_manager.get_llm_cjk_reject_threshold_percentage(self.project_path)
        self.translation_service.set_prompt_template(pt)
        self.translation_service.set_prompt_template_multi_locale(pt_multi)
        self.translation_service.set_cjk_reject_threshold_percentage(cjk)
        self.translation_service.set_llm_model(self.settings_manager.get_llm_model(self.project_path))
        self.translation_service.set_llm_model_multi_locale(
            self.settings_manager.get_llm_model_multi_locale(self.project_path)
        )
        logger.info("LLM translation settings reloaded")

    def copy_text_to_clipboard(self, text: str) -> None:
        QApplication.clipboard().setText(text)

    def copy_cell_text(self, item: QTableWidgetItem) -> None:
        if item:
            self.copy_text_to_clipboard(item.text())

    def copy_default_translation(self, item: QTableWidgetItem, default_locale: str) -> None:
        row = item.row()
        key = self._translation_key_for_row(row)
        cat = self._get_translations_catalog()
        if cat and key in cat:
            default_text = cat[key].get_translation(default_locale)
            if default_text:
                self.copy_text_to_clipboard(default_text)

    def translate_selected_item(self, item: QTableWidgetItem, use_llm: bool = False) -> None:
        """Translate one non-key cell using Argos or LLM (same pipeline as Outstanding Items)."""
        row = item.row()
        col = item.column()
        if col == 0:
            return
        key = self._translation_key_for_row(row)
        locale = self.table.horizontalHeaderItem(col).text()
        self.translate_table_cell(row, col, key, locale, use_llm=use_llm)

    def translate_table_cell(
        self,
        row: int,
        col: int,
        key: Any,
        locale: str,
        use_llm: bool = False,
    ) -> None:
        """Run translation for a single table cell and refresh the item."""
        cat = self._get_translations_catalog()
        if not cat or key not in cat:
            return
        if not getattr(self, "translation_service", None):
            return
        group = cat[key]
        source_text, source_locale = group.get_source_text(self.default_locale)
        if not source_text:
            return
        groups = self._groups_for_key(key)
        context = build_prompt_context(groups, source_text)
        if use_llm:
            context = join_context(context, build_rules_context(group.project_rules, source_text, [locale]))
            if self.settings_manager.get_llm_translation_examples_enabled(self.project_path):
                examples = self._create_translation_examples()
                context = join_context(context, examples.text_for(key, source_text, [locale]))
            excerpts = self._create_source_excerpts(self.translation_service.llm)
            if excerpts:
                excerpts.add(key, groups)
                context = join_context(context, excerpts.text_for(key))

        def ask(_locales, correction=None):
            return {locale: self.translation_service.translate(
                text=source_text,
                target_locale=locale,
                context=join_context(context, correction),
                use_llm=use_llm,
                source_locale=source_locale,
            )}

        # Argos gives the same answer to the same text, so only the LLM is asked again. The second
        # attempt is for a missing answer; it is not repeated because of errors.
        for attempt in range(2 if use_llm else 1):
            try:
                checked, _stop = check_answers(
                    self._answer_checker(), source_text, ask([locale]), source_locale,
                    ask if use_llm and attempt == 0 else None,
                )
                if locale in checked:
                    self.table.setItem(row, col, self._create_answer_item(*checked[locale]))
                    QTimer.singleShot(0, lambda: self.table.viewport().update())
                    return
            except Exception as e:
                if use_llm and attempt == 0:
                    continue
                logger.error(_("Translation failed for {0} → {1}: {2}").format(key, locale, e))

    def confirm_delete_translation_group(self, key_display: str) -> bool:
        """Show confirmation dialog before deleting a translation group."""
        reply = QMessageBox.warning(
            self,
            _("Delete Translation Key"),
            _("Delete translation key \"{0}\" from all locales?\n\n"
              "This will remove the key from written translation files on save/update.").format(
                key_display,
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return reply == QMessageBox.StandardButton.Yes
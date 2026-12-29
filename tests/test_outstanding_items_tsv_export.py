"""Tests for ui.translation_windows.outstanding_items.tsv_export."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PyQt6.QtWidgets import QApplication, QMessageBox
    _HAS_PYQT6 = True
except Exception:
    QApplication = None
    QMessageBox = None
    _HAS_PYQT6 = False

from unittest.mock import patch

from test_utils import isolated_settings_and_cache_env
from utils.translations import _


class TestSanitizeExportText:
    def test_replaces_tabs_newlines_and_carriage_returns_with_spaces(self):
        from ui.translation_windows.outstanding_items.tsv_export import sanitize_export_text

        assert sanitize_export_text("a\tb\nc\rd") == "a b c d"

    def test_none_becomes_empty_string(self):
        from ui.translation_windows.outstanding_items.tsv_export import sanitize_export_text

        assert sanitize_export_text(None) == ""


class TestTruncateExportText:
    def test_short_text_is_unchanged(self):
        from ui.translation_windows.outstanding_items.tsv_export import truncate_export_text

        assert truncate_export_text("hello", max_len=280) == "hello"

    def test_text_at_exact_limit_is_unchanged(self):
        from ui.translation_windows.outstanding_items.tsv_export import truncate_export_text

        text = "x" * 10
        assert truncate_export_text(text, max_len=10) == text

    def test_long_text_is_truncated_with_ellipsis_and_total_length_preserved(self):
        from ui.translation_windows.outstanding_items.tsv_export import truncate_export_text

        text = "x" * 20
        result = truncate_export_text(text, max_len=10)
        assert result == "x" * 7 + "..."
        assert len(result) == 10


class TestEscapeMarkdown:
    def test_escapes_backslash_and_pipe_and_strips_newlines(self):
        from ui.translation_windows.outstanding_items.tsv_export import escape_markdown

        assert escape_markdown("a\\b|c\nd\re") == "a\\\\b\\|c d e"


class TestFormatLocaleList:
    def test_empty_set_is_empty_string(self):
        from ui.translation_windows.outstanding_items.tsv_export import format_locale_list

        assert format_locale_list(set(), ["en", "es", "fr"]) == ""

    def test_preserves_locales_order(self):
        from ui.translation_windows.outstanding_items.tsv_export import format_locale_list

        assert format_locale_list({"fr", "es"}, ["en", "es", "fr"]) == "es, fr"

    def test_appends_unknown_locales_sorted_after_ordered_ones(self):
        from ui.translation_windows.outstanding_items.tsv_export import format_locale_list

        result = format_locale_list({"es", "zz", "aa"}, ["en", "es", "fr"])
        assert result == "es, aa, zz"


class TestFormatLocaleValuePairs:
    def test_empty_set_is_empty_string(self):
        from ui.translation_windows.outstanding_items.tsv_export import format_locale_value_pairs
        from i18n.translation_group import TranslationGroup

        group = TranslationGroup("greeting", is_in_base=True)
        assert format_locale_value_pairs(group, set(), ["en", "es"]) == ""

    def test_pairs_are_ordered_and_sanitized(self):
        from ui.translation_windows.outstanding_items.tsv_export import format_locale_value_pairs
        from i18n.translation_group import TranslationGroup

        group = TranslationGroup("greeting", is_in_base=True)
        group.add_translation("es", "Hola\tque tal")
        group.add_translation("fr", "Bonjour")

        result = format_locale_value_pairs(group, {"fr", "es"}, ["en", "es", "fr"])
        assert result == "es=Hola que tal | fr=Bonjour"


class TestFormatFilledValuePairs:
    def test_empty_mapping_is_empty_string(self):
        from ui.translation_windows.outstanding_items.tsv_export import format_filled_value_pairs

        assert format_filled_value_pairs({}, ["en", "es"]) == ""

    def test_pairs_follow_locale_order_and_are_sanitized(self):
        from ui.translation_windows.outstanding_items.tsv_export import format_filled_value_pairs

        result = format_filled_value_pairs(
            {"zz": "Z", "fr": "Au\nrevoir", "es": "Adios"}, ["en", "es", "fr"]
        )
        assert result == "es=Adios | fr=Au revoir | zz=Z"


@pytest.mark.skipif(not _HAS_PYQT6, reason="PyQt6 not installed in this environment")
class TestExportOutstandingToTsv:
    @classmethod
    def setup_class(cls):
        cls._app = QApplication.instance() or QApplication([])

    def setup_method(self):
        self._env_ctx = isolated_settings_and_cache_env(prefix=".tmp_tsv_export_")
        self._env_ctx.__enter__()

    def teardown_method(self):
        self._env_ctx.__exit__(None, None, None)

    def _make_current_invalid_groups(self, locales):
        from i18n.translation_group import TranslationGroup

        group = TranslationGroup("farewell", is_in_base=True)
        group.add_translation("en", "Bye")
        group.add_translation("es", "")  # missing
        invalid_locales = group.get_invalid_translations(locales, ignore_patterns=())
        return {group.key: (invalid_locales, group)}

    def test_shows_info_dialog_and_skips_file_dialog_when_nothing_to_export(self):
        from ui.translation_windows.outstanding_items import tsv_export

        with patch.object(QMessageBox, "information") as mock_info, patch(
            "ui.translation_windows.outstanding_items.tsv_export.QFileDialog"
        ) as mock_dialog:
            tsv_export.export_outstanding_to_tsv(None, {}, None, ["en", "es"])

        mock_info.assert_called_once()
        mock_dialog.getSaveFileName.assert_not_called()

    def test_writes_tsv_and_markdown_companion_files(self, tmp_path):
        from ui.translation_windows.outstanding_items import tsv_export

        locales = ["en", "es"]
        current_invalid_groups = self._make_current_invalid_groups(locales)
        out_path = tmp_path / "outstanding.tsv"

        with patch(
            "ui.translation_windows.outstanding_items.tsv_export.QFileDialog"
        ) as mock_dialog, patch.object(QMessageBox, "information") as mock_info:
            mock_dialog.getSaveFileName.return_value = (str(out_path), "TSV Files (*.tsv)")
            tsv_export.export_outstanding_to_tsv(None, current_invalid_groups, str(tmp_path), locales)

        assert mock_info.called
        assert out_path.exists()
        md_path = out_path.with_suffix(".md")
        assert md_path.exists()

        tsv_lines = out_path.read_text(encoding="utf-8").splitlines()
        headers = tsv_lines[0].split("\t")
        assert headers[0] == _("Translation Key")
        assert headers[3] == _("Missing")
        row = tsv_lines[1].split("\t")
        assert row[0] == "farewell"
        assert row[1] == "Bye"
        assert row[3] == "es"  # Missing column lists the "es" locale

        md_text = md_path.read_text(encoding="utf-8")
        assert "farewell" in md_text
        assert _("Missing locales: {0}").format("es") in md_text

    def test_default_save_path_is_under_the_project_directory(self, tmp_path):
        from ui.translation_windows.outstanding_items import tsv_export

        locales = ["en", "es"]
        current_invalid_groups = self._make_current_invalid_groups(locales)

        with patch(
            "ui.translation_windows.outstanding_items.tsv_export.QFileDialog"
        ) as mock_dialog, patch.object(QMessageBox, "information"):
            mock_dialog.getSaveFileName.return_value = ("", "")
            tsv_export.export_outstanding_to_tsv(
                None, current_invalid_groups, str(tmp_path), locales
            )

        default_name = mock_dialog.getSaveFileName.call_args[0][2]
        assert default_name == os.path.join(str(tmp_path), "outstanding_translation_keys.tsv")

    def _export(self, tmp_path, current_invalid_groups, locales, **kwargs):
        from ui.translation_windows.outstanding_items import tsv_export

        out_path = tmp_path / "outstanding.tsv"
        with patch(
            "ui.translation_windows.outstanding_items.tsv_export.QFileDialog"
        ) as mock_dialog, patch.object(QMessageBox, "information"):
            mock_dialog.getSaveFileName.return_value = (str(out_path), "TSV Files (*.tsv)")
            tsv_export.export_outstanding_to_tsv(
                None, current_invalid_groups, str(tmp_path), locales, **kwargs
            )
        tsv_lines = out_path.read_text(encoding="utf-8").splitlines()
        rows = [dict(zip(tsv_lines[0].split("\t"), line.split("\t"))) for line in tsv_lines[1:]]
        md_text = out_path.with_suffix(".md").read_text(encoding="utf-8")
        return rows, md_text

    def test_filled_columns_are_appended_after_existing_columns(self):
        from ui.translation_windows.outstanding_items.tsv_export import export_columns

        ids = [col_id for col_id, _label in export_columns()]
        assert ids[:11] == [
            "key", "default_value", "defined_without_error", "missing", "invalid_unicode",
            "invalid_braces", "invalid_leading_space", "invalid_newline",
            "invalid_character_set", "other_errors", "invalid_locale_values",
        ]
        assert ids[11:] == ["filled", "still_outstanding", "filled_locale_values"]

    def test_changed_protected_text_is_listed_under_other_errors(self, tmp_path):
        from i18n.translation_group import TranslationGroup

        group = TranslationGroup("hint", is_in_base=True)
        group.default_locale = "en"
        for locale, text in {"en": "Pass --no-upload", "fr": "Utilisez --no\u2011upload"}.items():
            group.add_translation(locale, text)
        locales = ["en", "fr"]
        invalid_locales = group.get_invalid_translations(locales, ignore_patterns=())
        rows, md_text = self._export(tmp_path, {group.key: (invalid_locales, group)}, locales)
        assert rows[0][_("Other Errors")] == "fr"
        assert rows[0][_("Still Outstanding")] == "fr"
        assert _("Locales with other errors: {0}").format("fr") in md_text

    def test_without_filled_values_filled_columns_are_empty_and_all_errors_outstanding(self, tmp_path):
        locales = ["en", "es", "fr"]
        rows, _md = self._export(tmp_path, self._make_partly_missing_groups(locales), locales)

        row = rows[0]
        assert row[_("Missing")] == "es, fr"
        assert row[_("Filled Locales")] == ""
        assert row[_("Still Outstanding")] == "es, fr"
        assert row[_("Filled Locale Values")] == ""

    def test_partly_filled_row_lists_filled_values_and_remaining_locales(self, tmp_path):
        locales = ["en", "es", "fr"]
        groups = self._make_partly_missing_groups(locales)
        key = next(iter(groups))

        rows, md_text = self._export(
            tmp_path, groups, locales, filled_values={key: {"es": "Adios"}}
        )

        row = rows[0]
        assert row[_("Missing")] == "es, fr"  # buckets describe the rows as loaded
        assert row[_("Filled Locales")] == "es"
        assert row[_("Still Outstanding")] == "fr"
        assert row[_("Filled Locale Values")] == "es=Adios"
        assert _("Filled locale values: {0}").format("es=Adios") in md_text

    def test_fully_filled_row_has_nothing_outstanding(self, tmp_path):
        locales = ["en", "es", "fr"]
        groups = self._make_partly_missing_groups(locales)
        key = next(iter(groups))

        rows, _md = self._export(
            tmp_path, groups, locales,
            filled_values={key: {"fr": "Au revoir", "es": "Adios"}},
        )

        assert rows[0][_("Filled Locales")] == "es, fr"
        assert rows[0][_("Still Outstanding")] == ""

    def test_duplicate_group_members_are_listed_in_markdown(self, tmp_path):
        from i18n.translation_group import TranslationGroup

        locales = ["en", "es", "fr"]
        groups = self._make_partly_missing_groups(locales)
        key = next(iter(groups))
        sibling = TranslationGroup("goodbye", is_in_base=True).key

        _rows, md_text = self._export(
            tmp_path, groups, locales,
            filled_values={key: {"es": "Adios"}},
            duplicate_groups={key: [key, sibling]},
        )

        assert _("Also applied on save to: {0}").format("goodbye") in md_text

    def test_filled_values_for_keys_not_in_table_get_own_markdown_section(self, tmp_path):
        from i18n.translation_group import TranslationGroup

        locales = ["en", "es", "fr"]
        groups = self._make_partly_missing_groups(locales)
        hidden = TranslationGroup("see_you", is_in_base=True)
        hidden.add_translation("en", "See you")
        hidden.add_translation("es", "Hasta luego")

        rows, md_text = self._export(
            tmp_path, groups, locales,
            filled_values={hidden.key: {"es": "Hasta luego"}},
            translations={**{k: g for k, (_inv, g) in groups.items()}, hidden.key: hidden},
        )

        assert len(rows) == 1  # the TSV keeps one row per outstanding key
        assert _("Pre-filled Keys Not Shown in the Table") in md_text
        assert "### see_you" in md_text
        assert _("Default locale value: {0}").format("See you") in md_text
        assert _("Filled locale values: {0}").format("es=Hasta luego") in md_text

    def _make_partly_missing_groups(self, locales):
        from i18n.translation_group import TranslationGroup

        group = TranslationGroup("farewell", is_in_base=True)
        group.add_translation("en", "Bye")
        group.add_translation("es", "")
        group.add_translation("fr", "")
        invalid_locales = group.get_invalid_translations(locales, ignore_patterns=())
        return {group.key: (invalid_locales, group)}

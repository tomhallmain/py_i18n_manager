"""TSV/Markdown export of outstanding translation rows for the Outstanding Items window.

Extracted as-is from OutstandingItemsWindow.export_outstanding_to_tsv and its formatting
helpers.
"""

from __future__ import annotations

import os

from PyQt6.QtWidgets import QFileDialog, QMessageBox

from utils.globals import config_manager
from utils.logging_setup import get_logger
from utils.translations import _

logger = get_logger(__name__)


def sanitize_export_text(value):
    return str(value or "").replace("\t", " ").replace("\r", " ").replace("\n", " ")


def truncate_export_text(value, max_len=280):
    text = str(value or "")
    if len(text) <= max_len:
        return text
    return text[: max_len - 3] + "..."


def escape_markdown(value):
    text = str(value or "")
    text = text.replace("\\", "\\\\")
    text = text.replace("|", "\\|")
    text = text.replace("\r", " ").replace("\n", " ")
    return text


def format_locale_list(locales_set, locales):
    """Format locale sets in the current locale order."""
    if not locales_set:
        return ""
    ordered = [loc for loc in locales if loc in locales_set]
    # Include any unexpected locales not present in `locales`
    extras = sorted([loc for loc in locales_set if loc not in locales])
    return ", ".join(ordered + extras)


def format_locale_value_pairs(group, locales_set, locales):
    if not locales_set:
        return ""
    ordered = [loc for loc in locales if loc in locales_set]
    extras = sorted([loc for loc in locales_set if loc not in locales])
    values = []
    for locale in ordered + extras:
        text = group.get_translation_as_text(locale)
        values.append(f"{locale}={sanitize_export_text(text)}")
    return " | ".join(values)


def export_columns():
    """``(column_id, label)`` pairs for the outstanding export, in TSV column order.

    Ids key the row dicts; labels are translated per call so the export follows the
    current UI language.
    """
    return [
        ("key", _("Translation Key")),
        ("default_value", _("Default Locale Value")),
        ("defined_without_error", _("Defined without Error")),
        ("missing", _("Missing")),
        ("invalid_unicode", _("Invalid Unicode")),
        ("invalid_braces", _("Invalid Braces")),
        ("invalid_leading_space", _("Invalid Leading Space")),
        ("invalid_newline", _("Invalid Newline")),
        ("invalid_character_set", _("Invalid Character Set")),
        ("invalid_locale_values", _("Invalid Locale Values")),
    ]


def export_outstanding_to_tsv(parent, current_invalid_groups, project_path, locales):
    """Export the current outstanding rows and invalid locale buckets to a TSV file.

    Args:
        parent: Widget to parent dialogs on.
        current_invalid_groups: ``{key: (invalid_locales, group)}`` as built by
            ``OutstandingItemsWindow.load_data``.
        project_path: Current project directory; used as the save dialog's default directory.
        locales: Ordered list of locale codes, used to order multi-locale cells.
    """
    if not current_invalid_groups:
        QMessageBox.information(parent, _("No Data"), _("There are no outstanding rows to export."))
        return

    default_locale = config_manager.get('translation.default_locale', 'en')
    columns = export_columns()
    # The Markdown table leaves out the long per-locale values; they go in the details section.
    markdown_columns = [(col_id, label) for col_id, label in columns if col_id != "invalid_locale_values"]

    lines = ["\t".join(label for _col_id, label in columns)]
    markdown_rows = []
    markdown_details = []

    for _key, (invalid_locales, group) in current_invalid_groups.items():
        # Keep Invalid Unicode aligned with current outstanding UI behavior
        # where invalid indices are grouped as critical with unicode.
        invalid_unicode = set(invalid_locales.invalid_unicode_locales) | set(invalid_locales.invalid_index_locales)
        missing = set(invalid_locales.missing_locales)
        invalid_braces = set(invalid_locales.invalid_brace_locales)
        invalid_leading_space = set(invalid_locales.invalid_leading_space_locales)
        invalid_newline = set(invalid_locales.invalid_newline_locales)
        invalid_character_set = set(invalid_locales.invalid_character_set_locales)

        all_error_locales = (
            missing
            | invalid_unicode
            | invalid_braces
            | invalid_leading_space
            | invalid_newline
            | invalid_character_set
        )

        default_value = group.get_translation_as_text(default_locale)
        defined_without_error = set()
        for locale in locales:
            value = group.get_translation(locale)
            vt = group.value_as_text(value)
            if vt and vt.strip() and locale not in all_error_locales:
                defined_without_error.add(locale)
        # Default locale is often not in `locales` list from header filtering in this window.
        if default_value and default_value.strip() and default_locale not in all_error_locales:
            defined_without_error.add(default_locale)

        invalid_locale_values = format_locale_value_pairs(group, all_error_locales, locales)
        row = {
            "key": group.key.msgid,
            "default_value": default_value,
            "defined_without_error": format_locale_list(defined_without_error, locales),
            "missing": format_locale_list(missing, locales),
            "invalid_unicode": format_locale_list(invalid_unicode, locales),
            "invalid_braces": format_locale_list(invalid_braces, locales),
            "invalid_leading_space": format_locale_list(invalid_leading_space, locales),
            "invalid_newline": format_locale_list(invalid_newline, locales),
            "invalid_character_set": format_locale_list(invalid_character_set, locales),
            "invalid_locale_values": truncate_export_text(invalid_locale_values),
        }
        # Keep TSV shape stable (no tabs/newlines in cell content)
        lines.append("\t".join(sanitize_export_text(row[col_id]) for col_id, _label in columns))
        markdown_rows.append(row)
        markdown_details.append(
            {
                "key": group.key.msgid,
                "default": default_value,
                "missing": missing,
                "invalid_unicode": invalid_unicode,
                "invalid_braces": invalid_braces,
                "invalid_leading_space": invalid_leading_space,
                "invalid_newline": invalid_newline,
                "invalid_character_set": invalid_character_set,
                "group": group,
            }
        )

    default_name = os.path.join(project_path or "", "outstanding_translation_keys.tsv")
    dialog_result = QFileDialog.getSaveFileName(
        parent,
        _("Export Outstanding TSV"),
        default_name,
        _("TSV Files (*.tsv);;All Files (*)"),
    )
    file_path = dialog_result[0]
    if not file_path:
        return

    try:
        with open(file_path, 'w', encoding='utf-8', newline='\n') as f:
            f.write("\n".join(lines) + "\n")

        md_path = os.path.splitext(file_path)[0] + ".md"
        with open(md_path, "w", encoding="utf-8", newline="\n") as f:
            f.write("# " + _("Outstanding Translation Export") + "\n\n")
            f.write("| " + " | ".join(escape_markdown(label) for _col_id, label in markdown_columns) + " |\n")
            f.write("|" + "|".join(["---"] * len(markdown_columns)) + "|\n")
            for row in markdown_rows:
                f.write(
                    "| "
                    + " | ".join(escape_markdown(row[col_id]) for col_id, _label in markdown_columns)
                    + " |\n"
                )
            f.write("\n## " + _("Invalid Issue Details") + "\n\n")
            for detail in markdown_details:
                f.write(f"### {escape_markdown(detail['key'])}\n")
                f.write("- " + _("Default locale value: {0}").format(
                    escape_markdown(detail["default"]),
                ) + "\n")
                category_rows = [
                    (_("Missing locales: {0}"), detail["missing"]),
                    (_("Invalid Unicode locales: {0}"), detail["invalid_unicode"]),
                    (_("Invalid braces locales: {0}"), detail["invalid_braces"]),
                    (_("Invalid leading-space locales: {0}"), detail["invalid_leading_space"]),
                    (_("Invalid newline locales: {0}"), detail["invalid_newline"]),
                    (_("Invalid character-set locales: {0}"), detail["invalid_character_set"]),
                ]
                for template, locales_set in category_rows:
                    if locales_set:
                        f.write("- " + template.format(
                            escape_markdown(format_locale_list(locales_set, locales))
                        ) + "\n")
                error_locales = (
                    detail["missing"] | detail["invalid_unicode"] | detail["invalid_braces"]
                    | detail["invalid_leading_space"] | detail["invalid_newline"]
                    | detail["invalid_character_set"]
                )
                f.write("- " + _("Invalid locale values: {0}").format(
                    escape_markdown(format_locale_value_pairs(detail["group"], error_locales, locales)),
                ) + "\n\n")

        QMessageBox.information(
            parent,
            _("Export Complete"),
            _("Exported {0} outstanding key(s) to:\n{1}\n\nMarkdown companion:\n{2}").format(
                len(current_invalid_groups),
                file_path,
                md_path,
            ),
        )
    except Exception as e:
        logger.error(_("Failed to export outstanding TSV: {0}").format(e))
        QMessageBox.critical(
            parent,
            _("Export Failed"),
            _("Could not export TSV file:\n{0}").format(str(e)),
        )

"""``apply``: enters the proposals of a correction list."""

import json
import sys

from cli_commands import EXIT_FINDINGS, EXIT_OK, CommandError
from cli_commands.project import add_format_option, add_pot_option, as_json, load_project
from cli_commands.writing import (
    add_plural_option, describe_changes, get_notes, require_plural_consent, require_safe_targets, write_locales,
)
from i18n.correction_list import (
    COLUMNS, CorrectionListError, CorrectionStatus, compare_rows, read_rows, rows_not_applied,
)
from i18n.translation_checks import AnswerChecker
from utils.translations import _

NAME = "apply"

STANDARD_INPUT = "-"
STATUS_APPLIED = "applied"
_REQUIRED_FIELDS = ("locale", "msgid", "current", "proposed")


def get_description():
    return _(
        "Enter the proposals of a correction list into the locale files. A proposal is only applied "
        "if the current text is still the one in the list and the proposal passes the checks."
    )


def add_options(parser):
    parser.add_argument("list", help=_("Correction list, or - for standard input"))
    parser.add_argument(
        "--input-format", choices=("tsv", "json"), default="tsv",
        help=_("Format of the list; JSON is a list of objects with the columns as fields"),
    )
    add_pot_option(parser)
    parser.add_argument("--dry-run", action="store_true", help=_("Only show what would be applied"))
    parser.add_argument("--include-failed", action="store_true", help=_("Apply proposals that fail a check too"))
    add_plural_option(parser)
    add_format_option(parser)


def _read_content(path):
    if path == STANDARD_INPUT:
        return sys.stdin.buffer.read()
    with open(path, "rb") as f:
        return f.read()


def _read_json_rows(content):
    try:
        items = json.loads(content)
    except ValueError as e:
        raise CommandError(_("The list is not valid JSON: {0}").format(e)) from e
    if not isinstance(items, list):
        raise CommandError(_("The list is not a JSON list of objects."))
    rows = []
    for number, item in enumerate(items, start=1):
        row = {name: item.get(name, "") for name in COLUMNS} if isinstance(item, dict) else {}
        if not row or any(name not in item for name in _REQUIRED_FIELDS) or not all(
            isinstance(value, str) for value in row.values()
        ):
            raise CommandError(_("Entry {0} of the list needs texts for these fields: {1}").format(
                number, ", ".join(_REQUIRED_FIELDS)
            ))
        rows.append(row)
    return rows


def _read_list(args):
    """The rows and the unreadable lines, as pairs of line number and reason."""
    content = _read_content(args.list)
    if args.input_format == "json":
        return _read_json_rows(content), []
    try:
        return read_rows(content)
    except CorrectionListError as e:
        raise CommandError(_("Could not read the correction list:\n{0}").format(e)) from e


def _describe(correction, applied):
    return {
        "locale": correction.row["locale"],
        "msgctxt": correction.key.context,
        "msgid": correction.key.msgid,
        "status": STATUS_APPLIED if applied else correction.status.value,
        "reason": "" if applied else correction.reason(),
        "catalog_text": correction.catalog_text,
    }


def _as_text(result):
    lines = [
        f"{row['locale']}: {row['msgid']!r}: {row['reason']}"
        for row in result["rows"] if row["status"] != STATUS_APPLIED
    ]
    lines += [f"{line['line']}: {line['reason']}" for line in result["unreadable_lines"]]
    if result["dry_run"]:
        applicable = sum(row["status"] == STATUS_APPLIED for row in result["rows"])
        return "\n".join([*lines, _("Would be applied: {0}. Nothing was written.").format(applicable)])
    lines.append(_("Applied: {0}").format(result["applied"]))
    return "\n".join([*lines, *describe_changes(result["changed_files"]), *result["notes"]])


def run(args):
    rows, line_errors = _read_list(args)
    project = load_project(args)
    manager = project.manager
    checker = AnswerChecker(project.default_locale, manager.load_project_rules(), project.ignore_patterns)
    corrections = compare_rows(rows, manager.translations, manager.locales, checker)
    accepted = {CorrectionStatus.APPLICABLE, *([CorrectionStatus.CHECK_FAILED] if args.include_failed else [])}
    selected = [correction for correction in corrections if correction.status in accepted]
    # Described before the write, which can remove stale messages from the catalog.
    selected_ids = {id(correction) for correction in selected}
    result = {
        "dry_run": args.dry_run,
        "applied": 0 if args.dry_run else len(selected),
        "rows": [_describe(correction, id(correction) in selected_ids) for correction in corrections],
        "unreadable_lines": [{"line": number, "reason": reason} for number, reason in line_errors],
        "changed_files": [],
        "notes": [],
    }
    if selected:
        locales = {correction.row["locale"] for correction in selected}
        require_safe_targets(project)
        require_plural_consent(project, locales, args.allow_plural_files)
        if not args.dry_run:
            for correction in selected:
                manager.translations[correction.key].add_translation(
                    correction.row["locale"], correction.row["proposed"]
                )
            result["changed_files"] = write_locales(project, locales)
            result["notes"] = get_notes(project, result["changed_files"])
    incomplete = bool(line_errors or rows_not_applied(corrections, selected))
    output = as_json(result) if args.format == "json" else _as_text(result)
    return output, EXIT_FINDINGS if incomplete else EXIT_OK

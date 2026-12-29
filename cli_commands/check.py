"""``check``: errors in a project's translations."""

import os
import sys

from cli_commands import EXIT_FINDINGS, EXIT_OK, CommandError
from cli_commands.project import add_format_option, add_locale_option, add_pot_option, as_json, load_project
from i18n.translation_checks import SEVERITY_ERROR, find_problems
from utils.globals import ProjectType
from utils.translations import _

NAME = "check"


def get_description():
    return _("Check the translations of a project. Nothing is written.")


def add_options(parser):
    add_locale_option(parser, _("Check only this locale; can be repeated"))
    add_pot_option(parser)
    add_format_option(parser)
    parser.add_argument("--strict", action="store_true", help=_("Exit with 1 for hints too"))


def _groups_to_check(project):
    manager, default_locale = project.manager, project.default_locale
    groups = project.base_groups
    if not groups:
        raise CommandError(_("No translations found in {0}").format(project.path))
    for group in groups:
        # gettext shows the msgid where the original's own catalog has no text.
        if manager._project_type == ProjectType.PYTHON and not group.get_translation_as_text(default_locale).strip():
            group.values.pop(default_locale, None)
    print(_("Checked {0} entries in {1} ({2}). Skipped {3} stale entries.").format(
        len(groups), os.path.abspath(project.path), ", ".join(manager.locales), len(manager.translations) - len(groups),
    ), file=sys.stderr)
    return groups


def _collect(groups, project, only_locales):
    return [
        (group, finding)
        for group in groups
        for finding in find_problems(
            group, project.translated_locales, ignore_patterns=project.ignore_patterns
        )
        if not only_locales or finding.locale in only_locales
    ]


def _as_json(found, errors, hints):
    return as_json({
        "errors": errors,
        "hints": hints,
        "findings": [
            {
                "check": finding.check_id,
                "severity": finding.severity,
                "locale": finding.locale,
                "msgctxt": group.key.context,
                "msgid": group.key.msgid,
                "text": group.get_translation_as_text(finding.locale),
                "description": finding.description,
            }
            for group, finding in found
        ],
    })


def _as_text(found, errors, hints):
    lines = []
    for group, finding in found:
        lines.append(f"{finding.locale}: {finding.severity}: {finding.description} [{finding.check_id}]")
        lines.append(f"    {str(group.key)!r}")
        text = group.get_translation_as_text(finding.locale)
        if text:
            lines.append(f"    {text!r}")
    lines.append(_("{0} error(s), {1} hint(s)").format(errors, hints))
    return "\n".join(lines)


def run(args):
    project = load_project(args)
    project.require_locales(args.locale)
    found = _collect(_groups_to_check(project), project, args.locale)
    errors = sum(finding.severity == SEVERITY_ERROR for _group, finding in found)
    hints = len(found) - errors
    output = (_as_json if args.format == "json" else _as_text)(found, errors, hints)
    failed = errors or (args.strict and hints)
    return output, EXIT_FINDINGS if failed else EXIT_OK

"""``check-quality``: the heuristics of the app's quality review. Every finding is a hint."""

import os
import re
import sys

from cli_commands import EXIT_FINDINGS, EXIT_OK
from cli_commands.project import add_format_option, add_locale_option, add_pot_option, as_json, load_project
from i18n.translation_group import TranslationKey
from i18n.translation_quality_review import collect_project_quality_findings
from utils.translations import _

NAME = "check-quality"


def get_description():
    return _("Review the quality of a project's translations. Every finding is a hint. Nothing is written.")


def add_options(parser):
    add_locale_option(parser, _("Check only this locale; can be repeated"))
    add_pot_option(parser)
    add_format_option(parser)
    parser.add_argument("--strict", action="store_true", help=_("Exit with 1 for hints too"))


def _collect(project, only_locales):
    """Findings as ``(finding, group, affected locales)``."""
    manager = project.manager
    result = collect_project_quality_findings(
        manager.translations,
        manager.locales,
        project.default_locale,
        manager.get_quality_review_excluded_msgids(),
        project.ignore_patterns,
        use_builtin_exclusions=manager.get_quality_review_use_builtin_exclusions(),
        quote_style_overrides=manager.get_quality_review_quote_style_overrides(),
        rules=manager.load_project_rules(),
    )
    found = []
    for finding in result.findings:
        # The notes list the locales; ";" separates groups of locales with the same text.
        locales = [finding.locale] if finding.locale else re.split(r"[,;]\s*", finding.notes)
        if only_locales and not set(only_locales) & set(locales):
            continue
        group = manager.translations[TranslationKey(finding.key_msgid, context=finding.key_context)]
        found.append((finding, group, locales))
    return found


def _as_json(found, default_locale):
    return as_json({
        "findings": [
            {
                "signal": finding.signal.value,
                "locales": locales,
                "stale": not group.is_in_base,
                "msgctxt": group.key.context,
                "msgid": group.key.msgid,
                "original": group.get_translation_as_text(default_locale),
                "texts": {locale: group.get_translation_as_text(locale) for locale in locales},
                "description": finding.signal.get_display_name(),
                "detail": finding.detail,
            }
            for finding, group, locales in found
        ],
    })


def _as_text(found, default_locale):
    lines = []
    for finding, group, locales in found:
        stale = "" if group.is_in_base else " " + _("(stale: not in the base file)")
        lines.append(
            f"{', '.join(locales)}: {finding.signal.get_display_name()} [{finding.signal.value}]{stale}"
        )
        if finding.detail:
            lines.append(f"    {finding.detail}")
        lines.append(f"    {str(group.key)!r}")
        for locale in (default_locale, *locales):
            lines.append(f"    {locale}: {group.get_translation_as_text(locale)!r}")
    lines.append(_("{0} finding(s), {1} of them in stale entries").format(
        len(found), sum(not group.is_in_base for _finding, group, _locales in found)
    ))
    return "\n".join(lines)


def run(args):
    project = load_project(args)
    project.require_locales(args.locale)
    manager = project.manager
    groups = manager.translations.values()
    print(_("Reviewed {0} entries in {1} ({2}), {3} of them stale.").format(
        len(groups),
        os.path.abspath(project.path),
        ", ".join(manager.locales),
        sum(not group.is_in_base for group in groups),
    ), file=sys.stderr)
    found = _collect(project, args.locale)
    output = (_as_json if args.format == "json" else _as_text)(found, project.default_locale)
    return output, EXIT_FINDINGS if args.strict and found else EXIT_OK

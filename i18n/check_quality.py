"""Command line quality review: ``python -m i18n.check_quality <project>``.

Runs the heuristics of the app's quality review with their built-in defaults. Like
``i18n.check`` it writes nothing. App modules are imported only after the user's paths
point to a temporary directory.
"""

import json
import os
import re
import sys

from i18n.check import EXIT_FINDINGS, EXIT_OK, load_manager, parse_args, require_locales, run_command

JSON_FORMAT_VERSION = 1


def _collect(manager, default_locale, only_locales):
    """Findings as ``(finding, group, affected locales)``."""
    from i18n.translation_group import TranslationKey
    from i18n.translation_quality_review import collect_project_quality_findings
    from utils.settings_manager import SettingsManager

    result = collect_project_quality_findings(
        manager.translations,
        manager.locales,
        default_locale,
        latin_ignore_patterns=SettingsManager.get_default_quality_review_script_ignore_patterns(),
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
    return json.dumps({
        "format_version": JSON_FORMAT_VERSION,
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
    }, ensure_ascii=False, indent=2)


def _as_text(found, default_locale):
    from utils.translations import _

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


def _run(args):
    from utils.translations import _

    manager = load_manager(args.project, args.default_locale, args.pot)
    require_locales(args.locale, manager.locales, args.default_locale)
    groups = manager.translations.values()
    print(_("Reviewed {0} entries in {1} ({2}), {3} of them stale.").format(
        len(groups),
        os.path.abspath(args.project),
        ", ".join(manager.locales),
        sum(not group.is_in_base for group in groups),
    ), file=sys.stderr)
    found = _collect(manager, args.default_locale, args.locale)
    output = (_as_json if args.format == "json" else _as_text)(found, args.default_locale)
    return output, EXIT_FINDINGS if args.strict and found else EXIT_OK


def main(argv=None):
    def parse():
        from utils.translations import _

        return parse_args(
            argv,
            "python -m i18n.check_quality",
            _("Review the quality of a project's translations. Every finding is a hint. Nothing is written."),
        )

    return run_command(parse, _run)


if __name__ == "__main__":
    sys.exit(main())

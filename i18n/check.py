"""Command line check of a project's translations: ``python -m i18n.check <project>``.

Writes neither to the project nor to the user's settings, config or logs. App modules
resolve those paths as they load, so they are imported only after the paths point to a
temporary directory.
"""

import argparse
import contextlib
import json
import logging
import os
import shutil
import sys

EXIT_OK = 0
EXIT_FINDINGS = 1
EXIT_FAILED = 2

JSON_FORMAT_VERSION = 1


class CheckError(Exception):
    """The project cannot be checked."""


def parse_args(argv, prog, description):
    from utils.translations import _

    parser = argparse.ArgumentParser(prog=prog, description=description)
    parser.add_argument("project", help=_("Project directory"))
    parser.add_argument("--locale", action="append", help=_("Check only this locale; can be repeated"))
    parser.add_argument("--default-locale", default="en", help=_("Locale of the original texts (default: en)"))
    parser.add_argument("--pot", metavar="NAME", help=_("POT file to check, without extension, if there are several"))
    parser.add_argument("--format", choices=("text", "json"), default="text", help=_("Output format"))
    parser.add_argument("--strict", action="store_true", help=_("Exit with 1 for hints too"))
    return parser.parse_args(argv)


def _choose_pot(manager, pot):
    from utils.translations import _

    domains = manager.list_pot_domains()
    if pot is None:
        # Checking only one of them unasked would look like a check of the whole project.
        if len(domains) > 1:
            raise CheckError(_("The project has several POT files. Choose one with --pot: {0}").format(
                ", ".join(domains)
            ))
    elif pot in domains:
        manager.set_pot_domain(pot)
    else:
        raise CheckError(_("POT file not found: {0}").format(pot))


def load_manager(project, default_locale, pot=None):
    """An I18NManager with the project's translations; raises CheckError if they cannot be read."""
    from i18n.i18n_manager import I18NManager
    from utils.translations import _

    if not os.path.isdir(project):
        raise CheckError(_("Project path does not exist: {0}").format(project))
    manager = I18NManager(project, intro_details={"translation.default_locale": default_locale})
    _choose_pot(manager, pot)
    results = manager.manage_translations()
    if not results.action_successful:
        raise CheckError(results.error_message or _("The translations could not be read."))
    if manager.unreadable_files:
        raise CheckError(_("Files that could not be read: {0}").format(", ".join(manager.unreadable_files)))

    if results.project_rule_errors:
        raise CheckError("\n".join([
            _("The rules file has errors: {0}").format(manager.get_project_rules_path()),
            *results.project_rule_errors,
        ]))
    for group in manager.translations.values():
        group.default_locale = default_locale
    return manager


def _groups_to_check(manager, project, default_locale):
    from utils.globals import ProjectType
    from utils.translations import _

    groups = [group for group in manager.translations.values() if group.is_in_base]
    if not groups:
        raise CheckError(_("No translations found in {0}").format(project))
    for group in groups:
        # gettext shows the msgid where the original's own catalog has no text.
        if manager._project_type == ProjectType.PYTHON and not group.get_translation_as_text(default_locale).strip():
            group.values.pop(default_locale, None)
    print(_("Checked {0} entries in {1} ({2}). Skipped {3} stale entries.").format(
        len(groups), os.path.abspath(project), ", ".join(manager.locales), len(manager.translations) - len(groups),
    ), file=sys.stderr)
    return groups


def require_locales(only_locales, locales, default_locale):
    from utils.translations import _

    unknown = sorted(set(only_locales or ()) - set(locales) - {default_locale})
    if unknown:
        raise CheckError(_("Locales not found in the project: {0}").format(", ".join(unknown)))


def _collect(groups, locales, default_locale, only_locales):
    from i18n.translation_checks import find_problems
    from utils.settings_manager import SettingsManager

    translated_locales = [locale for locale in locales if locale != default_locale]
    ignore_patterns = tuple(SettingsManager.get_default_quality_review_script_ignore_patterns())
    return [
        (group, finding)
        for group in groups
        for finding in find_problems(group, translated_locales, ignore_patterns=ignore_patterns)
        if not only_locales or finding.locale in only_locales
    ]


def _as_json(found, errors, hints):
    return json.dumps({
        "format_version": JSON_FORMAT_VERSION,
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
    }, ensure_ascii=False, indent=2)


def _as_text(found, errors, hints):
    from utils.translations import _

    lines = []
    for group, finding in found:
        lines.append(f"{finding.locale}: {finding.severity}: {finding.description} [{finding.check_id}]")
        lines.append(f"    {str(group.key)!r}")
        text = group.get_translation_as_text(finding.locale)
        if text:
            lines.append(f"    {text!r}")
    lines.append(_("{0} error(s), {1} hint(s)").format(errors, hints))
    return "\n".join(lines)


def _run(args):
    from i18n.translation_checks import SEVERITY_ERROR

    manager = load_manager(args.project, args.default_locale, args.pot)
    require_locales(args.locale, manager.locales, args.default_locale)
    groups = _groups_to_check(manager, args.project, args.default_locale)
    found = _collect(groups, manager.locales, args.default_locale, args.locale)
    errors = sum(finding.severity == SEVERITY_ERROR for _group, finding in found)
    hints = len(found) - errors
    output = (_as_json if args.format == "json" else _as_text)(found, errors, hints)
    failed = errors or (args.strict and hints)
    return output, EXIT_FINDINGS if failed else EXIT_OK


def run_command(parse, run):
    """Run a command in isolation from the user's files; returns its exit code.

    *parse* returns the arguments, *run* turns them into the output and the exit code.
    """
    from utils.smoke_test import SCRATCH_DIR_ENV, isolate_environment

    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    os.environ.pop(SCRATCH_DIR_ENV, None)
    scratch = isolate_environment()
    logging.disable(logging.INFO)
    stdout = sys.stdout
    try:
        args = parse()
        # Helpers that print() would mix their text into the result.
        with contextlib.redirect_stdout(sys.stderr):
            output, exit_code = run(args)
        print(output, file=stdout)
        return exit_code
    except Exception as e:
        # An uncaught exception would end with 1, the code for findings.
        print(e if isinstance(e, CheckError) else f"{type(e).__name__}: {e}", file=sys.stderr)
        return EXIT_FAILED
    finally:
        logging.shutdown()
        shutil.rmtree(scratch, ignore_errors=True)


def main(argv=None):
    def parse():
        from utils.translations import _

        return parse_args(
            argv, "python -m i18n.check", _("Check the translations of a project. Nothing is written.")
        )

    return run_command(parse, _run)


if __name__ == "__main__":
    sys.exit(main())

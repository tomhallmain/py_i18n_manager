"""``write``: brings the locale files in line with the base file."""

from cli_commands import EXIT_OK, CommandError
from cli_commands.project import add_format_option, add_locale_option, add_pot_option, load_project
from cli_commands.writing import (
    add_plural_option, format_changes, get_notes, require_plural_consent, require_safe_targets, write_locales,
)
from utils.translations import _

NAME = "write"


def get_description():
    return _(
        "Bring the locale files in line with the base file: add new entries, remove stale ones "
        "and repair spaces, newlines and escaped characters."
    )


def add_options(parser):
    add_locale_option(parser, _("Write only this locale; can be repeated"))
    add_pot_option(parser)
    add_plural_option(parser)
    add_format_option(parser)


def run(args):
    project = load_project(args)
    project.require_locales(args.locale, allow_default=False)
    locales = args.locale or project.manager.locales
    if not locales or not project.base_groups:
        # Without a base, every entry would count as stale and be removed.
        raise CommandError(_("No translations found in {0}").format(project.path))
    require_safe_targets(project)
    require_plural_consent(project, locales, args.allow_plural_files)
    changed = write_locales(project, locales)
    return format_changes(changed, get_notes(project, changed), args.format == "text"), EXIT_OK

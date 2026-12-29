"""``sync-base``: creates or updates the base file from the project's sources.

Uses the app's settings, since the header of a POT file is made of them. This can run code of
the project: Rails projects with a Gemfile are synchronized with ``bundle exec i18n-tasks``.
"""

from cli_commands import EXIT_OK
from cli_commands.project import (
    add_format_option, add_pot_option, choose_pot, load_translations, open_project, require_inside,
)
from cli_commands.runner import SYNC_COMMAND
from cli_commands.writing import fail, find_changes, format_changes, read_files, require_safe_targets
from utils.translations import _

NAME = SYNC_COMMAND


def get_description():
    return _(
        "Create or update the base file from the sources of a project, with the app's settings. "
        "This can run code of the project."
    )


def add_options(parser):
    add_pot_option(parser)
    add_format_option(parser)
    parser.set_defaults(app_settings=True)


def run(args):
    project = open_project(args)
    manager = project.manager
    choose_pot(project, args.pot)
    paths = manager.list_translation_file_paths()
    # Without files yet, there is nothing to load and the base file is created.
    if paths:
        load_translations(project, args.pot)
    require_safe_targets(project)
    require_inside([manager.get_pot_file_path()], project.allowed_roots)
    before = read_files(paths)
    successful = manager.generate_pot_file()
    changed = find_changes(before, read_files(manager.list_translation_file_paths()))
    if not successful:
        fail(manager.get_last_generate_base_error() or _("Failed to update base translation files."), changed)
    notes = [_("The command {0} adds new entries to the locale files.").format("write")] if changed else []
    return format_changes(changed, notes, args.format == "text"), EXIT_OK

"""``compile``: creates the MO files of a gettext project."""

import os

from cli_commands import EXIT_OK
from cli_commands.project import add_format_option, add_locale_option, add_pot_option, load_project
from cli_commands.writing import fail, find_changes, format_changes, read_files, require_safe_targets
from i18n.translation_manager_results import TranslationAction
from utils.globals import ProjectType
from utils.translations import _

NAME = "compile"


def get_description():
    return _("Compile the PO files of a Python project to MO files.")


def add_options(parser):
    add_locale_option(parser, _("Compile only this locale; can be repeated"))
    add_pot_option(parser)
    add_format_option(parser)


def run(args):
    project = load_project(args)
    project.require_locales(args.locale, allow_default=False)
    manager = project.manager
    if manager._project_type != ProjectType.PYTHON:
        notes = [_("Projects of this type have no files to compile.")]
        return format_changes([], notes, args.format == "text"), EXIT_OK
    require_safe_targets(project)
    locales = args.locale or manager.locales
    mo_files = [os.path.splitext(manager.get_po_file_path(locale))[0] + ".mo" for locale in locales]
    results = manager.create_results(TranslationAction.WRITE_MO_FILES)
    results.locale_statuses = {
        locale: status for locale, status in results.locale_statuses.items() if locale in locales
    }
    before = read_files(mo_files)
    manager.create_mo_files(results)
    changed = find_changes(before, read_files(mo_files))
    if results.failed_locales:
        fail(results.error_message, changed)
    return format_changes(changed, [], args.format == "text"), EXIT_OK

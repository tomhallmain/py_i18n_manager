"""``status``: what a project consists of and how far its translations are."""

import os

from cli_commands import EXIT_OK
from cli_commands.project import (
    add_format_option, add_pot_option, as_json, load_translations, needs_pot_choice, open_project,
)
from utils.translations import _

NAME = "status"

STATE_MISSING = "missing"
STATE_FUZZY = "fuzzy"
STATE_TRANSLATED = "translated"


def get_description():
    return _("Show the type, files and translation progress of a project. Nothing is written.")


def add_options(parser):
    add_pot_option(parser)
    add_format_option(parser)


def get_state(group, locale):
    """The state of a translation; one of the ``STATE_`` constants."""
    if group.get_missing_locales([locale]):
        return STATE_MISSING
    return STATE_FUZZY if locale in group.fuzzy_locales else STATE_TRANSLATED


def _collect(project, pot):
    manager = project.manager
    rules_path = manager.get_project_rules_path()
    status = {
        "project": os.path.abspath(project.path),
        "type": manager._project_type.value,
        "default_locale": project.default_locale,
        "pot_files": manager.list_pot_domains(),
        "pot": None,
        "rules_file": os.path.abspath(rules_path) if os.path.isfile(rules_path) else None,
        "entries": None,
        "stale": None,
        "locales": None,
    }
    # The user learns the names of the POT files here, so this command does without a choice.
    if needs_pot_choice(project, pot):
        return status
    load_translations(project, pot)
    groups = project.base_groups
    locales = {}
    for locale in project.translated_locales:
        states = [get_state(group, locale) for group in groups]
        locales[locale] = {
            state: states.count(state) for state in (STATE_TRANSLATED, STATE_MISSING, STATE_FUZZY)
        }
    status.update(
        pot=manager.get_pot_domain(),
        entries=len(groups),
        stale=len(manager.translations) - len(groups),
        locales=locales,
    )
    return status


def _as_text(status, type_name):
    lines = [
        _("Project: {0}").format(status["project"]),
        _("Project type: {0}").format(type_name),
        _("Default locale: {0}").format(status["default_locale"]),
    ]
    if status["pot_files"]:
        lines.append(_("POT files: {0}").format(", ".join(status["pot_files"])))
    if status["rules_file"]:
        lines.append(_("Rules file: {0}").format(status["rules_file"]))
    if status["entries"] is None:
        lines.append(_("Choose a POT file with --pot to see its translations."))
        return "\n".join(lines)
    if len(status["pot_files"]) > 1:
        lines.append(_("Selected POT file: {0}").format(status["pot"]))
    lines.append(_("Entries: {0}, stale: {1}").format(status["entries"], status["stale"]))
    for locale, counts in status["locales"].items():
        lines.append(_("{0}: {1} translated, {2} missing, {3} not confirmed").format(
            locale, counts[STATE_TRANSLATED], counts[STATE_MISSING], counts[STATE_FUZZY]
        ))
    return "\n".join(lines)


def run(args):
    project = open_project(args)
    status = _collect(project, args.pot)
    if args.format == "json":
        return as_json(status), EXIT_OK
    return _as_text(status, project.manager._project_type.get_display_name()), EXIT_OK

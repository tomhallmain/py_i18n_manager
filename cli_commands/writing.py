"""What the commands that write to a project have in common."""

import os
from typing import Dict, Iterable, List

from cli_commands import CommandError
from cli_commands.project import Project, as_json, require_inside
from i18n.plural_forms import PluralFormsError
from i18n.translation_manager_results import TranslationAction
from utils.globals import ProjectType
from utils.translations import _

PLURAL_OPTION = "--allow-plural-files"


def add_plural_option(parser):
    parser.add_argument(
        PLURAL_OPTION, action="store_true",
        help=_("Write files with plural forms too; the plural forms are kept, but cannot be edited"),
    )


def require_safe_targets(project: Project) -> None:
    """Refuse links in the locale folder that would lead a write out of the allowed folders."""
    if not project.allowed_roots:
        return
    locale_dir = os.path.dirname(project.manager.get_project_rules_path())
    for folder, folders, names in os.walk(locale_dir):
        paths = [os.path.join(folder, name) for name in folders]
        paths += [path for path in (os.path.join(folder, name) for name in names) if os.path.islink(path)]
        require_inside(paths, project.allowed_roots)


def read_files(paths: Iterable[str]) -> Dict[str, bytes]:
    """The contents of those files that exist, by absolute path."""
    contents = {}
    for path in paths:
        if os.path.isfile(path):
            with open(path, "rb") as f:
                contents[os.path.abspath(path)] = f.read()
    return contents


def find_changes(before: Dict[str, bytes], after: Dict[str, bytes]) -> List[str]:
    return sorted(path for path in {*before, *after} if before.get(path) != after.get(path))


def fail(message: str, changed: List[str]) -> None:
    """Raise CommandError; a write that failed for one locale can have changed the files of others."""
    if changed:
        message += "\n" + _("Files changed nevertheless: {0}").format(", ".join(changed))
    raise CommandError(message)


def require_plural_consent(project: Project, locales: Iterable[str], allowed: bool) -> None:
    plural_files = project.manager.find_plural_entries(locales)
    if plural_files and not allowed:
        raise CommandError("\n".join([
            str(PluralFormsError(plural_files)), _("To write them anyway, use {0}.").format(PLURAL_OPTION),
        ]))
    project.manager.set_plural_loss_allowed(allowed)


def write_locales(project: Project, locales: Iterable[str]) -> List[str]:
    """Write the translations in memory to the files of the locales; returns the changed files."""
    manager = project.manager
    before = read_files(manager.list_translation_file_paths())
    results = manager.manage_translations(TranslationAction.WRITE_PO_FILES, set(locales))
    changed = find_changes(before, read_files(manager.list_translation_file_paths()))
    if not results.action_successful:
        fail(results.error_message or _("The translations could not be written."), changed)
    return changed


def get_notes(project: Project, changed: List[str]) -> List[str]:
    """What the user should know after a write to translation files."""
    if not changed:
        return []
    project_type = project.manager._project_type
    if project_type == ProjectType.PYTHON:
        return [_("The MO files are not updated. Use the command {0} for that.").format("compile")]
    if project_type in (ProjectType.JAVA, ProjectType.JAVASCRIPT):
        return [_("Writing {0} projects is untested. Review the changes.").format(project_type.get_display_name())]
    return []


def format_changes(changed: List[str], notes: List[str], as_text: bool) -> str:
    if not as_text:
        return as_json({"changed_files": changed, "notes": notes})
    return "\n".join([*describe_changes(changed), *notes])


def describe_changes(changed: List[str]) -> List[str]:
    if not changed:
        return [_("No files changed.")]
    return [_("Changed files: {0}").format(len(changed)), *(f"    {path}" for path in changed)]

"""Opening a project for a command, and options that several commands have."""

import json
import os
from dataclasses import dataclass
from typing import Iterable, List, Optional, Tuple

from cli_commands import CommandError
from i18n.i18n_manager import I18NManager
from i18n.python.python_i18n_manager import POT_DOMAIN_SETTING
from i18n.translation_group import TranslationGroup
from utils.path_roots import is_inside
from utils.settings_copy import stored_project_path
from utils.settings_manager import SettingsManager
from utils.translations import _


def add_locale_option(parser, help_text):
    parser.add_argument("--locale", action="append", help=help_text)


def add_pot_option(parser):
    parser.add_argument("--pot", metavar="NAME", help=_("POT file to use, without extension, if there are several"))


def add_format_option(parser):
    parser.add_argument("--format", choices=("text", "json"), default="text", help=_("Output format"))


def as_json(data, format_version=1):
    return json.dumps({"format_version": format_version, **data}, ensure_ascii=False, indent=2)


@dataclass
class Project:
    manager: I18NManager
    path: str
    default_locale: str
    ignore_patterns: Tuple[str, ...]
    # Folders that must contain all files of the project; none means no restriction.
    allowed_roots: Tuple[str, ...] = ()

    @property
    def translated_locales(self) -> List[str]:
        return [locale for locale in self.manager.locales if locale != self.default_locale]

    @property
    def base_groups(self) -> List[TranslationGroup]:
        return [group for group in self.manager.translations.values() if group.is_in_base]

    def require_locales(self, locales, allow_default=True) -> None:
        """Raise CommandError if a locale is not in the project.

        The default locale can lack files of its own; ``allow_default`` accepts it regardless.
        """
        known = {*self.manager.locales, *([self.default_locale] if allow_default else [])}
        unknown = sorted(set(locales or ()) - known)
        if unknown:
            raise CommandError(_("Locales not found in the project: {0}").format(", ".join(unknown)))


def require_inside(paths: Iterable[str], roots: Tuple[str, ...]) -> None:
    """Raise CommandError for a path outside of the folders, if there are any."""
    for path in paths:
        if roots and not is_inside(path, roots):
            raise CommandError(_("Outside of the allowed folders: {0}").format(path))


def open_project(args) -> Project:
    """The project without its translations."""
    if not os.path.isdir(args.project):
        raise CommandError(_("Project path does not exist: {0}").format(args.project))
    roots = tuple(args.inside or ())
    require_inside([args.project], roots)
    # Without --app-settings, these are the bundled defaults.
    settings = SettingsManager()
    if args.app_settings:
        path = stored_project_path(args.project)
        if args.default_locale:
            settings.save_project_default_locale(path, args.default_locale)
        default_locale = settings.get_project_default_locale(path)
        ignore_patterns = settings.get_quality_review_script_ignore_patterns(path)
    else:
        path = args.project
        default_locale = args.default_locale or "en"
        ignore_patterns = settings.get_default_quality_review_script_ignore_patterns()
    manager = I18NManager(
        path,
        intro_details={**settings.get_intro_details(), "translation.default_locale": default_locale},
        settings_manager=settings if args.app_settings else None,
    )
    rules_path = manager.get_project_rules_path()
    require_inside([os.path.dirname(rules_path), rules_path], roots)
    return Project(manager, path, default_locale, tuple(ignore_patterns), roots)


def needs_pot_choice(project: Project, pot: Optional[str]) -> bool:
    """Whether there are several POT files and neither the option nor the app's settings name one."""
    manager = project.manager
    domains = manager.list_pot_domains()
    if pot is not None or len(domains) < 2:
        return False
    return not manager.settings_manager or (
        manager.settings_manager.get_project_setting(project.path, POT_DOMAIN_SETTING) not in domains
    )


def choose_pot(project: Project, pot: Optional[str]) -> None:
    """Manage the POT file of this name; raises CommandError if there is none or the choice is open."""
    manager = project.manager
    domains = manager.list_pot_domains()
    # Using only one of them unasked would look like a result for the whole project.
    if needs_pot_choice(project, pot):
        raise CommandError(_("The project has several POT files. Choose one with --pot: {0}").format(
            ", ".join(domains)
        ))
    if pot is not None:
        if pot not in domains:
            raise CommandError(_("POT file not found: {0}").format(pot))
        manager.set_pot_domain(pot)


def load_translations(project: Project, pot: Optional[str]) -> None:
    """Read the project's translations; raises CommandError if that is not possible in full."""
    manager = project.manager
    choose_pot(project, pot)
    require_inside(manager.list_translation_file_paths(), project.allowed_roots)
    results = manager.manage_translations()
    if not results.action_successful:
        message = results.error_message or _("The translations could not be read.")
        if not manager.settings_manager:
            message += "\n" + _(
                "The project was read as {0}. With --app-settings, the type set in the app applies."
            ).format(manager._project_type.get_display_name())
        raise CommandError(message)
    if manager.unreadable_files:
        raise CommandError(_("Files that could not be read: {0}").format(", ".join(manager.unreadable_files)))
    require_valid_rules(project, results.project_rule_errors)
    for group in manager.translations.values():
        group.default_locale = project.default_locale


def require_valid_rules(project: Project, errors) -> None:
    if errors:
        raise CommandError("\n".join([
            _("The rules file has errors: {0}").format(project.manager.get_project_rules_path()), *errors,
        ]))


def load_project(args) -> Project:
    """The project with its translations."""
    project = open_project(args)
    load_translations(project, args.pot)
    return project

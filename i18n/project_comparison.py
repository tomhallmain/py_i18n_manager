"""Searching several projects, and comparing one project's translations with those of the others.

Only reads the projects. Messages of two projects belong together if they have the same source
text or, between gettext projects, the same msgid.
"""

import copy
import os
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Dict, FrozenSet, Iterable, List, Mapping, Optional, Sequence, Tuple

from .i18n_manager import I18NManager
from .python.python_i18n_manager import POT_DOMAIN_SETTING
from .translation_group import TranslationGroup, TranslationKey, unescape_unicode
from utils.globals import ProjectType
from utils.logging_setup import get_logger
from utils.settings_manager import SettingsManager
from utils.translations import _

logger = get_logger("project_comparison")


class ProjectReadError(Exception):
    """The translations of a project could not be read in full."""


class Catalog:
    """The translations of one project: those in its files, or a copy of those in memory.

    ``manager`` is only set for a catalog read from the files; no one else uses it then.
    """

    def __init__(self, path: str, source: I18NManager, groups: Iterable[TranslationGroup],
                 manager: Optional[I18NManager] = None):
        self.path = path
        self.manager = manager
        self.default_locale = source.default_locale
        self.locales = list(source.locales)
        self.is_gettext = source._project_type == ProjectType.PYTHON
        self.pot_domain = source.get_pot_domain()
        # The project's POT files other than the one that was read.
        self.unused_pot_files = [name for name in source.list_pot_domains() if name != self.pot_domain]
        # Without the stale messages, which writing the catalog removes.
        self.groups = [group for group in groups if group.is_in_base]
        for group in self.groups:
            group.default_locale = self.default_locale
        self._by_text: Optional[Dict[str, List[TranslationGroup]]] = None

    @property
    def translated_locales(self) -> List[str]:
        return sorted(locale for locale in self.locales if locale != self.default_locale)

    def group_for(self, key: TranslationKey) -> Optional[TranslationGroup]:
        return next((group for group in self.groups if group.key == key), None)

    def source_text(self, group: TranslationGroup) -> str:
        text, _locale = group.get_source_text(self.default_locale)
        return unescape_unicode(text) or group.key.msgid

    def match_texts(self, group: TranslationGroup) -> FrozenSet[str]:
        """The texts by which the message is found in another project."""
        texts = {self.source_text(group)}
        if self.is_gettext:
            texts.add(group.key.msgid)
        return frozenset(text for text in texts if text.strip())

    def find(self, texts: Iterable[str]) -> List[TranslationGroup]:
        """The messages that have one of the texts as a match text."""
        if self._by_text is None:
            self._by_text = {}
            for group in self.groups:
                for text in self.match_texts(group):
                    self._by_text.setdefault(text, []).append(group)
        found = {id(group): group for text in texts for group in self._by_text.get(text, ())}
        return list(found.values())


def copy_catalog(path: str, manager: I18NManager) -> Catalog:
    """A copy of the translations in memory, which another thread can read while they change."""
    def copied(group: TranslationGroup) -> TranslationGroup:
        group = copy.copy(group)
        group.values = dict(group.values)
        group.fuzzy_locales = set(group.fuzzy_locales)
        return group

    return Catalog(path, manager, [copied(group) for group in list(manager.translations.values())])


def read_catalog(path: str, settings_manager: SettingsManager) -> Catalog:
    """Read a project's files; raises ProjectReadError if that is not possible in full."""
    manager = I18NManager(path, intro_details=settings_manager.get_intro_details(), settings_manager=settings_manager)
    results = manager.manage_translations()
    if not results.action_successful:
        raise ProjectReadError(results.error_message or _("The translations could not be read."))
    if manager.unreadable_files:
        raise ProjectReadError(_("Files that could not be read: {0}").format(
            ", ".join(os.path.basename(file) for file in manager.unreadable_files)
        ))
    if not manager.translations:
        raise ProjectReadError(_("The project has no translations."))
    return Catalog(path, manager, manager.translations.values(), manager)


def name_projects(paths: Sequence[str]) -> Dict[str, str]:
    """Project paths by a unique name: the folder name, with its parent folder if several have it."""
    folder_names = [os.path.basename(os.path.normpath(path)) for path in paths]
    named: Dict[str, str] = {}
    for path, folder_name in zip(paths, folder_names):
        name = folder_name
        if folder_names.count(folder_name) > 1:
            name = f"{os.path.basename(os.path.dirname(os.path.normpath(path)))}/{folder_name}"
        unique, number = name, 2
        while unique in named:
            unique, number = f"{name} ({number})", number + 1
        named[unique] = path
    return named


class ProjectCatalogs:
    """The catalogs of several projects, read when they are needed and again when files changed.

    To be used by one thread at a time.
    """

    def __init__(
        self, settings_manager: SettingsManager, paths: Sequence[str],
        read: Callable[[str, SettingsManager], Catalog] = read_catalog,
    ):
        self.projects = name_projects(paths)
        self._settings_manager = settings_manager
        self._read = read
        self._cache: Dict[str, Tuple[Catalog, tuple]] = {}
        self._open: Optional[Catalog] = None

    def set_paths(self, paths: Sequence[str]) -> None:
        self.projects = name_projects(paths)

    def set_open(self, catalog: Optional[Catalog]) -> None:
        """Use this catalog for its project; its files can lack changes that are not written yet."""
        self._open = catalog

    @property
    def open(self) -> Optional[Catalog]:
        return self._open

    def name_of(self, path: Optional[str]) -> Optional[str]:
        return next((name for name, known in self.projects.items() if known == path), None)

    def get(self, name: str) -> Catalog:
        """The current catalog; raises ProjectReadError."""
        path = self.projects[name]
        if self._open and self._open.path == path:
            return self._open
        cached = self._cache.get(path)
        if cached and cached[1] == self._fingerprint(cached[0]):
            return cached[0]
        try:
            catalog = self._read(path, self._settings_manager)
        except ProjectReadError:
            raise
        except Exception as e:
            logger.error(_("Could not read the project {0}: {1}").format(path, e), exc_info=True)
            raise ProjectReadError(str(e)) from e
        self._cache[path] = (catalog, self._fingerprint(catalog))
        return catalog

    def _fingerprint(self, catalog: Catalog) -> tuple:
        """What the catalog was read from: the files and the settings that choose them."""
        files = []
        for path in sorted(catalog.manager.list_translation_file_paths()):
            try:
                stat = os.stat(path)
            except OSError:
                continue
            files.append((path, stat.st_mtime_ns, stat.st_size))
        settings = self._settings_manager
        return (
            settings.get_project_type(catalog.path),
            settings.get_project_setting(catalog.path, POT_DOMAIN_SETTING),
            settings.get_project_default_locale(catalog.path),
            *files,
        )


class ComparisonStatus(Enum):
    DIFFERENT = "different"
    MISSING = "missing"
    UNCONFIRMED = "unconfirmed"
    PLURAL_FORMS = "has_plural_forms"
    SAME = "same"
    NO_LOCALE = "no_such_locale"
    NO_MESSAGE = "no_such_message"

    def get_translated_value(self) -> str:
        return {
            ComparisonStatus.DIFFERENT: _("Different text"),
            ComparisonStatus.MISSING: _("Not translated"),
            ComparisonStatus.UNCONFIRMED: _("Same text, not confirmed (fuzzy)"),
            ComparisonStatus.PLURAL_FORMS: _("Plural forms, not supported"),
            ComparisonStatus.SAME: _("Same text"),
            ComparisonStatus.NO_LOCALE: _("Locale not in the project"),
            ComparisonStatus.NO_MESSAGE: _("Message not in the project"),
        }[self]


# What entering the wanted text would change.
APPLICABLE_STATUSES = frozenset({ComparisonStatus.DIFFERENT, ComparisonStatus.MISSING})


@dataclass(frozen=True)
class Reference:
    """A message with the texts, by locale, that other projects are compared with."""

    source: str
    match_texts: FrozenSet[str]
    texts: Mapping[str, str]
    message_context: str = ""


@dataclass(frozen=True)
class ComparisonRow:
    project: str
    path: str
    locale: str
    status: ComparisonStatus
    source: str
    wanted: str
    # As stored in the compared project; empty without a message there.
    current: str = ""
    key: Optional[TranslationKey] = None
    # Whether the message has the same gettext context in both projects.
    same_context: bool = True

    @property
    def is_applicable(self) -> bool:
        return self.status in APPLICABLE_STATUSES and self.key is not None


@dataclass
class Comparison:
    """The result for all projects compared. ``errors`` has the reason per project not read."""

    reference_name: str
    rows: List[ComparisonRow] = field(default_factory=list)
    errors: Dict[str, str] = field(default_factory=dict)
    # Names of the projects that were read.
    compared: List[str] = field(default_factory=list)
    # POT files that were not compared, by project.
    unused_pot_files: Dict[str, List[str]] = field(default_factory=dict)


def references_of(
    catalog: Catalog, groups: Iterable[TranslationGroup], locales: Optional[Sequence[str]] = None
) -> List[Reference]:
    """The messages with their confirmed translations; those without any, or with plural forms, are left out."""
    references = []
    for group in groups:
        if group.has_plural:
            continue
        texts = {}
        for locale in locales or catalog.translated_locales:
            # Lists of values, as Rails has them, cannot be entered by the app.
            if locale in group.fuzzy_locales or not isinstance(group.values.get(locale), str):
                continue
            text = group.get_translation_unescaped_as_text(locale)
            if text.strip():
                texts[locale] = text
        if texts:
            references.append(Reference(
                catalog.source_text(group), catalog.match_texts(group), texts, group.message_context
            ))
    return references


def compare(
    catalogs: ProjectCatalogs, reference_name: str, references: Sequence[Reference], targets: Sequence[str],
    with_absent: bool = True, on_project: Callable[[str], None] = lambda _name: None,
) -> Comparison:
    """Compare the references with each target project.

    ``with_absent`` also adds rows for messages and locales that a project does not have.
    """
    result = Comparison(reference_name)
    for name in targets:
        on_project(name)
        try:
            catalog = catalogs.get(name)
        except ProjectReadError as e:
            result.errors[name] = str(e)
            continue
        result.compared.append(name)
        if catalog.unused_pot_files:
            result.unused_pot_files[name] = catalog.unused_pot_files
        for reference in references:
            rows = _compare_reference(name, catalog, reference)
            result.rows.extend(row for row in rows if with_absent or row.key is not None)
    return result


def _compare_reference(name: str, catalog: Catalog, reference: Reference) -> List[ComparisonRow]:
    groups = catalog.find(reference.match_texts)
    # A message with the same context is the counterpart; the others mean something else then.
    groups = [group for group in groups if group.message_context == reference.message_context] or groups
    rows = []
    for locale, wanted in reference.texts.items():
        if locale == catalog.default_locale:
            # There it is the source text, not a translation.
            continue
        absent = None
        if locale not in catalog.locales:
            absent = ComparisonStatus.NO_LOCALE
        elif not groups:
            absent = ComparisonStatus.NO_MESSAGE
        if absent:
            rows.append(ComparisonRow(name, catalog.path, locale, absent, reference.source, wanted))
            continue
        for group in groups:
            current = group.get_translation_unescaped_as_text(locale)
            if group.has_plural:
                status = ComparisonStatus.PLURAL_FORMS
            elif not current.strip():
                status = ComparisonStatus.MISSING
            elif current != wanted:
                status = ComparisonStatus.DIFFERENT
            elif locale in group.fuzzy_locales:
                status = ComparisonStatus.UNCONFIRMED
            else:
                status = ComparisonStatus.SAME
            rows.append(ComparisonRow(
                name, catalog.path, locale, status, reference.source, wanted,
                group.get_translation_as_text(locale), group.key,
                group.message_context == reference.message_context,
            ))
    return rows


@dataclass(frozen=True)
class SearchHit:
    project: str
    key: TranslationKey
    source: str
    texts: Mapping[str, str]
    # 0: a text equals the search text, 1: contains it.
    rank: int
    has_plural: bool = False


def search(name: str, catalog: Catalog, text: str, locales: Optional[Sequence[str]] = None) -> List[SearchHit]:
    """Messages whose key, source text or translation contains ``text``, in any case.

    With ``locales``, a hit has their translations and only these are searched; without, it has
    those that contain the text.
    """
    wanted = text.strip().casefold()
    if not wanted:
        return []
    hits = []
    for group in catalog.groups:
        source = catalog.source_text(group)
        texts = {
            locale: group.get_translation_unescaped_as_text(locale)
            for locale in catalog.translated_locales if not locales or locale in locales
        }
        found = {locale: value for locale, value in texts.items() if wanted in value.casefold()}
        searched = [group.key.msgid, source, *found.values()]
        if not any(wanted in value.casefold() for value in searched):
            continue
        rank = 0 if any(wanted == value.strip().casefold() for value in searched) else 1
        shown = {locale: value for locale, value in texts.items() if value} if locales else found
        hits.append(SearchHit(name, group.key, source, shown, rank, group.has_plural))
    return hits

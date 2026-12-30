from collections import defaultdict
from datetime import datetime
import glob
import os
import shutil
import sys
import time
import re
import polib
from babel.messages.catalog import Catalog
from babel.messages.extract import extract_from_dir
from babel.messages.pofile import write_po

from i18n.translation_group import TranslationGroup, TranslationKey
from ..changed_messages import link_former_messages
from ..translation_manager_results import TranslationManagerResults, TranslationAction, LocaleStatus
from ..invalid_translation_groups import InvalidTranslationGroups
from ..i18n_manager_base import I18NManagerBase
from ..plural_forms import PluralFormsError, count_plural_entries

from utils.logging_setup import get_logger
from utils.translations import _
from utils.utils import Utils

logger = get_logger("python_i18n_manager")

# Argument positions Babel extracts per function; ``(n, 'c')`` marks the message context.
GETTEXT_KEYWORDS = {
    '_': None,
    'gettext': None,
    'ngettext': (1, 2),
    'pgettext': ((1, 'c'), 2),
    'npgettext': ((1, 'c'), 2, 3),
}

# Gettext domain of a project that has no translation files yet.
DEFAULT_POT_DOMAIN = "base"

# Project setting with the domain to manage if the project has several POT files.
POT_DOMAIN_SETTING = "pot_domain"

class PythonI18NManager(I18NManagerBase):
    """Manages the Python internationalization (i18n) workflow for translation files.
    
    This manager supports Python projects using gettext-style internationalization.
    It can handle standard Python gettext usage with Babel integration.
    
    The workflow for managing Python translations consists of several steps:
    
    1. POT File Generation:
       - Scan Python source files for translatable strings using Babel
       - Generate the POT file (base.pot by default) containing all extracted strings
       - Each string becomes a msgid in the POT file
    
    2. Base Translation Set:
       - Parse the POT file to establish the base set of translations
       - Each msgid from POT becomes a TranslationGroup marked as 'in_base'
       - This represents the current, valid set of strings needing translation
    
    3. Locale Translations:
       - Parse existing PO files for each locale (e.g., fr/LC_MESSAGES/base.po)
       - Each PO file may contain:
         * Translations for current base strings
         * Missing translations (empty msgstr)
         * Stale translations (msgid not in current base)
         * Invalid translations (Unicode/format string issues)
    
    4. Translation Management:
       - Track missing translations for each locale
       - Identify invalid Unicode sequences
       - Identify invalid format string indices
       - Allow user to fix/add translations via UI
    
    5. PO File Updates:
       - Write updated PO files for each locale
       - Include only translations for current base strings
       - Exclude stale translations not in current base
       - Maintain proper headers and metadata
    
    A project can have several POT files, one per gettext domain, e.g. base.pot and admin.pot,
    each with PO and MO files of the same name. One domain is managed at a time.
    
    The class provides methods to handle each step of this workflow and maintains
    the state of translations in memory between file operations.
    """
    
    MSGID = "msgid"
    MSGSTR = "msgstr"

    def __init__(self, directory, locales=[], intro_details=None, settings_manager=None):
        logger.info(f"Initializing PythonI18NManager with directory: {directory}, locales: {locales}")
        super().__init__(directory, locales, intro_details, settings_manager)
        self._pot_keys: set[TranslationKey] = set()  # keys in the POT file when it was last read
        # Chosen once and then kept, so that a catalog in memory is never written to the files of
        # another domain when POT files are added.
        self._pot_domain: str | None = None
        self._last_generate_base_error: str | None = None
        
    @property
    def default_locale(self) -> str:
        """Get the default locale for this project.
        
        Returns:
            str: Project-specific default locale if available, otherwise global default
        """
        if self.settings_manager:
            return self.settings_manager.get_project_default_locale(self._directory)
        else:
            return self.intro_details.get('translation.default_locale', 'en')

    def _detect_locale_directory(self):
        """Detect which directory structure is being used (locale or locales).
        
        Returns:
            str: The name of the locale directory being used ('locale' or 'locales')
        """
        locale_dir = os.path.join(self._directory, "locale")
        locales_dir = os.path.join(self._directory, "locales")
        
        # Check if both directories exist
        if os.path.isdir(locale_dir) and os.path.isdir(locales_dir):
            logger.warning(_("Both 'locale' and 'locales' directories exist. Using 'locale' by default."))
            return "locale"
        
        # Check if locale directory exists
        if os.path.isdir(locale_dir):
            logger.info(_("Using 'locale' directory structure"))
            return "locale"
        
        # Check if locales directory exists
        if os.path.isdir(locales_dir):
            logger.info(_("Using 'locales' directory structure"))
            return "locales"
        
        # If neither exists, default to 'locale'
        logger.info(_("No locale directory found. Defaulting to 'locale' directory structure"))
        return "locale"

    def set_directory(self, directory):
        """Set a new project directory and reset translation state.
        
        Args:
            directory (str): The new project directory path
        """
        logger.debug(f"Setting new project directory: {directory}")
        self._directory = directory
        self._reset_catalog()
        self._pot_domain = None
        self.intro_details = {
            "first_author": "AUTHOR NAME <author@example.com>",
            "last_translator": "Translator Name <translator@example.com>",
            "application_name": "APPLICATION",
            "version": "1.0"
        }
        # Note: settings_manager is preserved when changing directory
        # Detect which directory structure is being used
        self._locale_dir = self._detect_locale_directory()

    def _reset_catalog(self) -> None:
        """Drop the translations in memory."""
        self.translations: dict[TranslationKey, TranslationGroup] = {}
        self._pot_keys = set()
        self.written_locales = set()
        self.locales = []
        self.clear_queued_deleted_keys()

    def _find_pot_files(self) -> dict[str, str]:
        """POT files by domain: those in the locale directory, or in the project directory if it has none."""
        for folder in (os.path.join(self._directory, self._locale_dir), self._directory):
            files = sorted(glob.glob(os.path.join(glob.escape(folder), "*.pot")))
            if files:
                return {self._domain_of(path): path for path in files}
        return {}

    @staticmethod
    def _domain_of(path: str) -> str:
        return os.path.splitext(os.path.basename(path))[0]

    def list_pot_domains(self) -> list[str]:
        return list(self._find_pot_files())

    def get_pot_domain(self) -> str:
        if self._pot_domain is None:
            self._pot_domain = self._choose_pot_domain()
        return self._pot_domain

    def _choose_pot_domain(self) -> str:
        """The domain saved for the project, else the default one, else the first."""
        domains = self.list_pot_domains()
        if not domains:
            # Without a POT file, PO files show the name if they agree on one.
            po_files = glob.glob(os.path.join(
                glob.escape(os.path.join(self._directory, self._locale_dir)), "*", "LC_MESSAGES", "*.po"
            ))
            names = {self._domain_of(path) for path in po_files}
            return names.pop() if len(names) == 1 else DEFAULT_POT_DOMAIN
        if self.settings_manager:
            saved = self.settings_manager.get_project_setting(self._directory, POT_DOMAIN_SETTING)
            if saved in domains:
                return saved
        return DEFAULT_POT_DOMAIN if DEFAULT_POT_DOMAIN in domains else domains[0]

    def set_pot_domain(self, domain: str) -> None:
        if domain not in self.list_pot_domains():
            raise ValueError(f"Not a POT file of the project: {domain}")
        if domain != self.get_pot_domain():
            self._reset_catalog()
            self._pot_domain = domain

    def _update_pot_domain(self) -> None:
        """Choose again if the POT file of the domain is gone and there are others."""
        domains = self.list_pot_domains()
        if domains and self.get_pot_domain() not in domains:
            self._reset_catalog()
            self._pot_domain = None

    def create_results(self, action: TranslationAction) -> TranslationManagerResults:
        return TranslationManagerResults.create(
            self._directory, action, self._locale_dir, self.get_pot_domain(), self.get_pot_file_path()
        )

    def create_mo_files(self, results: TranslationManagerResults):
        for locale in results.locale_statuses:
            if results.locale_statuses[locale].has_po_file:
                if not self._create_mo_file(locale):
                    results.failed_locales.append(locale)
            else:
                results.failed_locales.append(locale)
        if results.failed_locales:
            results.extend_error_message(_("Failed to create MO files for locales: {0}").format(
                results.failed_locales,
            ))

    def _create_mo_file(self, locale: str):
        """Create a MO file from a PO file using polib.
        
        Args:
            locale (str): Locale code
            
        Returns:
            bool: True if successful, False otherwise
        """
        try:
            po_directory = os.path.join(self._directory, self._locale_dir, locale, "LC_MESSAGES")
            po_file = os.path.join(po_directory, f"{self.get_pot_domain()}.po")
            mo_file = os.path.join(po_directory, f"{self.get_pot_domain()}.mo")
            
            # Load PO file and save as MO
            po = polib.pofile(po_file, encoding='utf-8')
            po.save_as_mofile(mo_file)
            
            logger.info(_("Created mo for locale {0}").format(locale))
            # print() reaches the status pane when this runs inside a TranslationWorker task.
            print(_("Created mo for locale {0}").format(locale))
            return True

        except Exception as e:
            logger.error(_("Error while creating mo file for locale {0}: {1}").format(
                locale,
                e,
            ))
            print(_("Error while creating mo file for locale {0}: {1}").format(
                locale,
                e,
            ))
            return False

    def _total_locales_for_statistics(self, results: TranslationManagerResults) -> int:
        return len(results.locale_statuses)

    def manage_translations(self, action: TranslationAction = TranslationAction.CHECK_STATUS, modified_locales: set[str] = None):
        """Manage translations based on the specified action.
        
        Args:
            action (TranslationAction): The action to perform. Defaults to CHECK_STATUS.
            modified_locales (set, optional): Set of locales that have been modified and need updating.
            
        Returns:
            TranslationManagerResults: Results of the translation management operation.
        """
        if action in (TranslationAction.CHECK_STATUS, TranslationAction.QUALITY_REVIEW):
            self._update_pot_domain()
        results = self.create_results(action)
        results.default_locale = self.default_locale
        results.failed_locales = []
        results.action_successful = True
        
        try:
            # Get POT and PO files
            pot_file, po_files = self.gather_files()
            logger.debug(f"Found POT file: {pot_file}")
            logger.debug(f"Found PO files: {len(po_files)}")
            
            # TODO: Investigate false positives in status check after PO updates
            # Possible causes to check:
            # 1. Translation state not being properly reset between write and check
            # 2. Cache/memory state of translations persisting after file updates
            # 3. File system delays in updating PO files before status check
            # 4. Stale translations not being properly purged after writes
            # 5. Locale status tracking getting out of sync with file state
            
            # Parse files and fill translations for status load or quality review
            if action in (TranslationAction.CHECK_STATUS, TranslationAction.QUALITY_REVIEW):
                # Parse POT file if it exists
                if results.has_pot_file:
                    self._parse_pot(pot_file)
                
                # Parse existing PO files
                if results.has_locale_dir:
                    self._fill_translations(po_files)
                link_former_messages(self.translations.values(), self.locales)
            
            self._populate_translation_statistics(results, action)

            # Perform requested action
            if action == TranslationAction.WRITE_PO_FILES:
                # Fix any invalid translations that we can before writing files
                if self.fix_invalid_translations():
                    logger.debug("Applied fixes for invalid translations")
                self.write_po_files(modified_locales, results)
            elif action == TranslationAction.WRITE_MO_FILES:
                self.create_mo_files(results)
            elif action == TranslationAction.GENERATE_POT:
                if not self.generate_pot_file():
                    results.action_successful = False
                    results.extend_error_message(_("Failed to generate POT file"))

            if action == TranslationAction.CHECK_STATUS:
                self.apply_latest_translation_file_mtime(results)
            
            results.determine_action_successful()
            return results
        
        except Exception as e:
            results.action_successful = False
            results.error_message = str(e)
            return results

    def get_po_file_path(self, locale):
        return os.path.join(
            self._directory, self._locale_dir, locale, "LC_MESSAGES", f"{self.get_pot_domain()}.po"
        )
    
    def get_pot_file_path(self):
        """Get the path to the POT file of the managed domain, which need not exist.
        
        Returns:
            str: Path to the POT file
        """
        domain = self.get_pot_domain()
        return self._find_pot_files().get(domain) or os.path.join(
            self._directory, self._locale_dir, f"{domain}.pot"
        )

    def list_translation_file_paths(self) -> list[str]:
        """POT and all matching PO files (same domain as :meth:`gather_files`)."""
        try:
            pot_file, po_files = self.gather_files()
            paths = [pot_file] + list(po_files)
            return [p for p in paths if os.path.isfile(p)]
        except Exception:
            return []

    def gather_files(self):
        """The POT file of the managed domain and its PO files."""
        pot_files = self._find_pot_files()
        if not pot_files:
            raise Exception(_("Invalid number of POT files found: ") + "0")
        domain = self.get_pot_domain()
        if domain not in pot_files:
            raise Exception(_("POT file not found: {0}").format(self.get_pot_file_path()))
        pot_file = pot_files[domain]
        search_dir = os.path.join(self._directory, self._locale_dir)
        if not os.path.isdir(search_dir):
            search_dir = os.path.dirname(pot_file)
        po_files = []
        for path in glob.glob(os.path.join(glob.escape(search_dir), "**", "*.po"), recursive=True):
            name = self._domain_of(path)
            if name == domain:
                po_files.append(path)
            elif name not in pot_files:
                logger.warning(_("Invalid PO file found in directory: {0}").format(
                    os.path.basename(path),
                ))
        return pot_file, po_files

    def _parse_pot(self, POT):
        """Parse a POT file using polib.
        
        Args:
            POT (str): Path to the POT file
        """
        logger.debug(f"Parsing POT file: {POT}")
        # Use include_obsolete=True and include_previous=True to ensure comments are parsed
        po = polib.pofile(POT, encoding='utf-8', include_obsolete=True, include_previous=True)
        logger.debug(f"Found {len(po)} entries in POT file")
        
        previous_keys, self._pot_keys = self._pot_keys, set()
        for entry in po:
            if entry.msgid and entry.msgid.strip():
                group = TranslationGroup.from_polib_entry(entry, is_in_base=True)
                self.translations[group.key] = group
                self._pot_keys.add(group.key)
        # Only messages that were in the file: a key replaced in the app is not in it yet.
        for key in previous_keys - self._pot_keys:
            if key in self.translations:
                self.translations[key].is_in_base = False

    def get_msgid(self, line):
        msgid = line[7:-2]
        return msgid

    def _get_po_locale(self, PO):
        _dirname1 = os.path.dirname(PO)
        _dirname2 = os.path.dirname(_dirname1)
        return os.path.basename(_dirname2)

    @staticmethod
    def _entries_by_key(po) -> dict[TranslationKey, polib.POEntry]:
        """The entries with a text. An obsolete one counts only if its key has no active entry."""
        entries = {}
        for entry in po:
            if entry.msgid and entry.msgid.strip():
                key = TranslationKey.from_entry(entry)
                if entry.obsolete and key in entries and not entries[key].obsolete:
                    continue
                entries[key] = entry
        return entries

    def _parse_po(self, PO, locale):
        """Parse a PO file using polib.
        
        Args:
            PO (str): Path to the PO file
            locale (str): Locale code
        """
        logger.debug(f"Parsing PO file: {PO} for locale: {locale}")
        # Use include_obsolete=True and include_previous=True to ensure comments are parsed
        po = polib.pofile(PO, encoding='utf-8', include_obsolete=True, include_previous=True)
        logger.debug(f"Found {len(po)} entries in PO file")
        
        # Initialize counters
        total_entries = 0
        entries_with_newlines = 0
        entries_with_explicit_newlines = 0
        entries_with_actual_newlines = 0
        total_explicit_newlines = 0
        total_actual_newlines = 0
        entries_with_comments = 0
        explicit_newline = '\\n'
        actual_newline = '\n'
        
        for entry in self._entries_by_key(po).values():
            total_entries += 1
            
            # Debug logging for comment handling
            if entry.comment or entry.tcomment:
                entries_with_comments += 1
            
            # Debug logging for newline handling
            if entry.msgstr and ('\n' in entry.msgstr or '\\n' in entry.msgstr):
                entries_with_newlines += 1
                has_explicit = explicit_newline in entry.msgstr
                has_actual = actual_newline in entry.msgstr
                
                # logger.debug(f"Found newlines in msgstr for msgid '{entry.msgid}':")
                # logger.debug(f"  Raw msgstr: {repr(entry.msgstr)}")
                if has_explicit:
                    entries_with_explicit_newlines += 1
                    total_explicit_newlines += entry.msgstr.count(explicit_newline)
                    # logger.debug(f"  Number of '\\n' sequences: {entry.msgstr.count(explicit_newline)}")
                # else:
                    # logger.debug(f"  Contains '\\n': {has_explicit}")
                if has_actual:
                    entries_with_actual_newlines += 1
                    total_actual_newlines += entry.msgstr.count(actual_newline)
                    # logger.debug(f"  Number of actual newlines: {entry.msgstr.count(actual_newline)}")
                # else:
                    # logger.debug(f"  Contains actual newline: {has_actual}")
            
            group = TranslationGroup.from_polib_entry(entry, is_in_base=False)
            group = self.translations.setdefault(group.key, group)
            if entry.msgid_plural and not entry.obsolete:
                # The POT file can lack the plural that a PO file has.
                group.has_plural = True
            group.add_translation(locale, entry.msgstr)
            if 'fuzzy' in entry.flags:
                group.fuzzy_locales.add(locale)
            else:
                group.fuzzy_locales.discard(locale)
        
        # Log summary statistics
        logger.info(f"PO file {PO} statistics:")
        logger.info(f"  Total entries: {total_entries}")
        logger.info(f"  Entries with comments: {entries_with_comments}")
        logger.info(f"  Entries with any newlines: {entries_with_newlines}")
        logger.info(f"  Entries with explicit '\\n': {entries_with_explicit_newlines}")
        logger.info(f"  Total '\\n' sequences: {total_explicit_newlines}")
        logger.info(f"  Entries with actual newlines: {entries_with_actual_newlines}")
        logger.info(f"  Total actual newlines: {total_actual_newlines}")

    def _fill_translations(self, PO_files):
        for PO in PO_files:
            locale = self._get_po_locale(PO)
            if not locale in self.locales:
                self.locales.append(locale)
            self._parse_po(PO, locale)

    def write_new_files(self, PO_files):
        for PO in PO_files:
            locale = self._get_po_locale(PO)
            logger.info(_("Writing new file {0} to {1}").format(
                locale,
                PO,
            ))
            # print() reaches the status pane when this runs inside a TranslationWorker task.
            print(_("Writing new file {0} to {1}").format(locale, PO))
            self.write_po_file(PO, locale)

    def find_plural_entries(self, locales=None) -> dict[str, int]:
        """PO files with plural forms; :meth:`write_po_file` keeps them, but not texts entered for them."""
        if locales is None:
            po_files = glob.glob(os.path.join(
                glob.escape(os.path.join(self._directory, self._locale_dir)), "*", "LC_MESSAGES",
                glob.escape(f"{self.get_pot_domain()}.po"),
            ))
        else:
            po_files = [self.get_po_file_path(locale) for locale in locales]
        counts = {path: count_plural_entries(path) for path in po_files if os.path.isfile(path)}
        return {path: count for path, count in counts.items() if count}

    def write_po_files(self, modified_locales: set[str], results: TranslationManagerResults):
        """Write PO files for modified locales.
        
        Args:
            modified_locales (set[str]): Set of locales to update. If None, updates all locales.
            results (TranslationManagerResults): Results object to track failures
        """
        locales_to_update = modified_locales or results.locale_statuses.keys()
        successful_updates = []

        if not self._plural_loss_allowed:
            # Checked for all locales up front so that a refusal leaves every file untouched.
            plural_files = self.find_plural_entries(locales_to_update)
            if plural_files:
                error = PluralFormsError(plural_files)
                logger.warning(str(error))
                results.extend_error_message(str(error))
                return
        
        for locale in locales_to_update:
            if locale in results.locale_statuses:
                if self.write_locale_po_file(locale):
                    successful_updates.append(locale)
                else:
                    results.failed_locales.append(locale)
                    
        if results.failed_locales:
            results.extend_error_message(_("Failed to write PO files for locales: {0}").format(
                results.failed_locales,
            ))
            
        # Set flag if any PO files were successfully updated
        if successful_updates:
            results.po_files_updated = True
            results.updated_locales = successful_updates

    def write_po_file(self, po_file, locale):
        """Write the translations for a locale to a PO file.

        In an existing file, only what differs is changed. Header fields, flags, comments of
        translators and plural forms are kept, and a file without differences is not written.
        Entries whose message is not in the base are removed, except that a translation which is
        still suggested for a similar message stays as an obsolete entry.
        
        Args:
            po_file (str): Path to the PO file
            locale (str): Locale code

        Raises:
            PluralFormsError: If the existing file has plural forms and the user has not agreed to the write
        """
        if not self._plural_loss_allowed and os.path.isfile(po_file):
            plural_count = count_plural_entries(po_file)
            if plural_count:
                raise PluralFormsError({po_file: plural_count})

        try:
            before = newline = None
            if os.path.isfile(po_file):
                po = polib.pofile(po_file, encoding='utf-8')
                with open(po_file, 'rb') as f:
                    newline = '\r\n' if b'\r\n' in f.read() else '\n'
                before = str(po)
            else:
                po = polib.POFile()
            if not po.metadata:
                po.metadata = self._new_po_metadata(locale)
                if before is not None:
                    before = str(po)

            self._update_po_entries(po, locale)
            if str(po) == before:
                logger.debug(f"PO file is up to date: {po_file}")
            else:
                po.metadata['PO-Revision-Date'] = time.strftime('%Y-%m-%d %H:%M%z')
                if 'utf-8' not in po.metadata.get('Content-Type', '').lower():
                    po.metadata['Content-Type'] = 'text/plain; charset=UTF-8'
                try:
                    po.save(po_file, newline=newline)
                except Exception as e:
                    logger.error(_("Error saving PO file: {0}").format(e))
                    logger.error(_("File path: {0}").format(po_file))
                    logger.error(_("Number of entries: {0}").format(len(po)))
                    raise
                logger.debug(f"Wrote {len(po)} entries to PO file: {po_file}")
            
            # Mark this locale as having been written to
            self.written_locales.add(locale)
            
            # If all locales have been written to at least once, purge stale translations
            if self.written_locales.issuperset(self.locales):
                self._purge_stale_translations()
                
        except Exception as e:
            logger.error(_("Failed to write PO file for locale {0}: {1}").format(
                locale,
                e,
            ))
            raise

    def _new_po_metadata(self, locale) -> dict[str, str]:
        """Header fields for a PO file that has none."""
        now = time.strftime('%Y-%m-%d %H:%M%z')
        return {
            'Project-Id-Version': self.intro_details["version"],
            'POT-Creation-Date': now,
            'PO-Revision-Date': now,
            'Last-Translator': self.intro_details["last_translator"],
            'Language': locale,
            'Language-Team': f"{locale} Team <<EMAIL>>",
            'MIME-Version': '1.0',
            'Content-Type': 'text/plain; charset=UTF-8',
            'Content-Transfer-Encoding': '8bit',
            'Plural-Forms': 'nplurals=2; plural=(n != 1);'
        }

    def _update_po_entries(self, po, locale) -> None:
        """Bring the entries in line with the translations in memory and the messages of the base.

        The order of the file is kept; a new entry follows the one that precedes it in the base.
        """
        entries = self._entries_by_key(po)
        kept = set()
        new_after = defaultdict(list)
        previous = None
        for group in self.translations.values():
            if not group.is_in_base:
                continue
            msgstr = group.get_translation_unescaped(locale) or ""
            entry = entries.get(group.key)
            if entry is None:
                entry = polib.POEntry(
                    msgid=group.key.msgid,
                    msgstr=msgstr,
                    msgctxt=group.key.context or None,
                    flags=['fuzzy'] if locale in group.fuzzy_locales else [],
                )
                new_after[previous].append(entry)
            else:
                previous = id(entry)
                kept.add(previous)
                entry.obsolete = False
                # Plural forms are not in memory, so neither are they changed nor confirmed.
                if not entry.msgid_plural:
                    entry.msgstr = msgstr
                    if 'fuzzy' in entry.flags and locale not in group.fuzzy_locales:
                        entry.flags = [flag for flag in entry.flags if flag != 'fuzzy']
                        # The former source text explains why the translation was not confirmed.
                        entry.previous_msgctxt = entry.previous_msgid = entry.previous_msgid_plural = None

            # Source comments and references come from the base, comments of translators from the file.
            comment = (group.usage_comment or "").strip('#\n')
            if entry.comment.strip('#\n') != comment:
                entry.comment = comment
            entry.occurrences = list(group.occurrences)
            if not entry.tcomment and group.tcomment:
                entry.tcomment = group.tcomment.strip('#\n')

        for group in self.translations.values():
            if group.is_in_base and group.get_former_translation(locale):
                entry = entries.get(group.former.key)
                if entry is not None and id(entry) not in kept:
                    entry.obsolete = True
                    kept.add(id(entry))

        updated = new_after[None]
        for entry in po:
            if id(entry) in kept or not entry.msgid.strip():
                updated.append(entry)
            updated.extend(new_after.get(id(entry), ()))
        po[:] = updated

    def _purge_stale_translations(self):
        """Remove translations that are not in base once all locales have been written."""
        stale_keys = [key for key, group in self.translations.items() if not group.is_in_base]
        for key in stale_keys:
            del self.translations[key]
        if stale_keys:
            logger.debug(f"Purged {len(stale_keys)} stale translations")

    def get_POT_intro_details(self, locale="en", first_author="THOMAS HALL", year=None, application_name="APPLICATION", version="1.0", last_translator=""):
        timestamp = time.strftime('%Y-%m-%d %H:%M%z')
        year = time.strftime('%Y') if year is None else year
        return f'''# {application_name} TRANSLATIONS
# {first_author}, {year}.
#
msgid ""
msgstr ""
"Project-Id-Version: {version}\\n"
"POT-Creation-Date: {timestamp}\\n"
"PO-Revision-Date: {timestamp}\\n"
"Last-Translator: {last_translator}\\n"
"Language: {locale}\\n"
"Language-Team: {locale} Team <<EMAIL>>\\n"
"MIME-Version: 1.0\\n"
"Content-Type: text/plain; charset=UTF-8\\n"
"Content-Transfer-Encoding: 8bit\\n"


'''

    def write_locale_po_file(self, locale):
        """Write the PO file for a specific locale.
        
        Args:
            locale (str): The locale code to write the PO file for
            
        Returns:
            bool: True if successful, False otherwise
        """
        try:
            po_file = self.get_po_file_path(locale)
            if not os.path.exists(po_file):
                logger.warning(_("PO file not found for locale {0}: {1}").format(
                    locale,
                    po_file,
                ))
                return False
                
            self.write_po_file(po_file, locale)
            return True
        except Exception as e:
            logger.error(_("Error writing PO file for locale {0}: {1}").format(
                locale,
                e,
            ))
            return False

    def generate_pot_file(self):
        """Generate the POT file of the managed domain using Babel.
        TODO double check that polib doesn't actually support this out of the box
        
        Returns:
            bool: True if successful, False otherwise
        """
        self._last_generate_base_error = self.get_pot_generation_error()
        if self._last_generate_base_error:
            logger.error(self._last_generate_base_error)
            return False
        try:
            # Check if we should use Babel configuration
            if self._get_babel_cfg_path() != "":
                return self._generate_pot_file_with_babel()
            else:
                return self._generate_pot_file_with_default()
        except Exception as e:
            logger.error(_("Error generating POT file: {0}").format(e))
            return False

    def _get_project_root(self) -> str:
        """Get the project root directory (one level up from locale dir if needed)
        
        Returns:
            str: Project root directory path
        """
        project_dir = self._directory
        if project_dir.endswith(self._locale_dir):
            project_dir = os.path.dirname(project_dir)
        return project_dir

    def _get_domain_babel_cfg_path(self) -> str:
        """Where the Babel configuration of the managed domain alone is, or would be."""
        return os.path.join(self._get_project_root(), f"babel-{self.get_pot_domain()}.cfg")

    def get_pot_generation_error(self) -> str | None:
        """With several POT files, each needs a Babel configuration that selects its sources."""
        domain = self.get_pot_domain()
        cfg_path = self._get_domain_babel_cfg_path()
        if os.path.isfile(cfg_path) or not set(self.list_pot_domains()) - {domain}:
            return None
        return _(
            "The project has several POT files. {0} can only be generated with a Babel configuration "
            "of its own, {1}; without it, the file would receive the texts of the whole project."
        ).format(f"{domain}.pot", cfg_path)

    def _get_babel_cfg_path(self) -> str:
        """Get the path to a valid babel.cfg file, or empty string if none found.

        A configuration for the managed domain, such as babel-admin.cfg, takes precedence.
        
        Returns:
            str: Path to babel.cfg file or empty string if not found
        """
        domain_path = self._get_domain_babel_cfg_path()
        if os.path.isfile(domain_path):
            logger.info(_("Found babel.cfg file: {0}").format(domain_path))
            return domain_path

        project_dir = self._get_project_root()
        
        # Check for auto-detected babel.cfg in project root
        auto_detected_path = os.path.join(project_dir, "babel.cfg")
        if os.path.exists(auto_detected_path):
            logger.info(_("Found babel.cfg file: {0}").format(
                auto_detected_path,
            ))
            return auto_detected_path
            
        # Check for configured path in settings
        if self.settings_manager:
            configured_path = self.settings_manager.get_project_setting(
                self._directory, 'babel_cfg_path', ''
            )
            if configured_path and os.path.exists(configured_path):
                logger.info(_("Using configured babel.cfg file: {0}").format(
                    configured_path,
                ))
                return configured_path
                
        return ""

    def _create_catalog(self) -> Catalog:
        """Create a new Babel catalog with current project metadata.
        
        Returns:
            Catalog: New Babel catalog instance
        """
        now = datetime.now()
        return Catalog(
            project=self.intro_details["application_name"],
            version=self.intro_details["version"],
            copyright_holder=self.intro_details["first_author"],
            msgid_bugs_address=self.intro_details["last_translator"],
            creation_date=now,
            revision_date=now
        )

    def _write_pot_file(self, catalog: Catalog, method_name: str) -> bool:
        """Write a catalog to a POT file with post-processing.
        
        Args:
            catalog (Catalog): Babel catalog to write
            method_name (str): Name of the method for logging
            
        Returns:
            bool: True if successful, False otherwise
        """
        try:
            # Write the catalog to a POT file
            pot_file = self.get_pot_file_path()
            with open(pot_file, 'wb') as f:
                write_po(f, catalog, width=120)
            
            # Post-process the file to remove format flag lines
            # TODO this is a hack to remove the format flag lines, it's not the right
            # long-term solution, but it's a quick fix.
            with open(pot_file, 'r', encoding='utf-8') as f:
                lines = f.readlines()
            
            # Filter out lines that start with "#, " and write back to the file
            with open(pot_file, 'w', encoding='utf-8') as f:
                for line in lines:
                    if not line.startswith('#, '):
                        f.write(line)
            
            logger.info(_("Successfully generated {0} with {1}: {2} entries").format(
                os.path.basename(pot_file),
                method_name,
                len(catalog),
            ))
            return True
            
        except Exception as e:
            logger.error(_("Error writing POT file: {0}").format(e))
            return False

    def _generate_pot_file_with_babel(self) -> bool:
        """Generate POT file using Babel configuration file.
        
        Returns:
            bool: True if successful, False otherwise
        """
        try:
            import configparser
            
            babel_cfg_path = self._get_babel_cfg_path()
            if not babel_cfg_path:
                logger.error(_("No babel.cfg file found"))
                return False
                
            project_dir = self._get_project_root()
            
            # Ensure locale directory exists
            locale_dir = os.path.join(project_dir, self._locale_dir)
            os.makedirs(locale_dir, exist_ok=True)
            
            logger.info(_("Generating POT file using Babel config: {0}").format(
                babel_cfg_path,
            ))
            
            # Parse babel.cfg file to get method_map
            config = configparser.ConfigParser()
            config.read(babel_cfg_path)
            
            # Build method_map from babel.cfg
            method_map = []
            
            # Check for [extractors] section (standard format)
            if 'extractors' in config:
                for pattern, extractor in config['extractors'].items():
                    method_map.append((pattern, extractor))
            
            # Check for [extractor: pattern] format (alternative format)
            for section_name in config.sections():
                if ':' in section_name:
                    # Format: [python: **.py] -> extractor=python, pattern=**.py
                    extractor, pattern = section_name.split(':', 1)
                    method_map.append((pattern.strip(), extractor.strip()))
            
            # If no extractors found, fall back to Python-only
            if not method_map:
                logger.warning(_("No extractors found in babel.cfg, falling back to Python-only"))
                method_map = [('**.py', 'python')]
            
            # Create catalog and extract messages
            catalog = self._create_catalog()
            
            # Extract messages using Babel configuration
            for filename, lineno, message, comments, context in extract_from_dir(
                project_dir,
                method_map=method_map,
                keywords=GETTEXT_KEYWORDS,
                comment_tags=('TRANSLATORS:',),
                strip_comment_tags=True
            ):
                catalog.add(message, None, [(filename, lineno)], auto_comments=comments, context=context)
            
            return self._write_pot_file(catalog, "Babel config")
            
        except Exception as e:
            logger.error(_("Error generating POT file with Babel: {0}").format(e))
            return False

    def _generate_pot_file_with_default(self) -> bool:
        """Generate POT file using the default method (current implementation).
        
        Returns:
            bool: True if successful, False otherwise
        """
        try:
            project_dir = self._get_project_root()
                
            # Ensure locale directory exists
            locale_dir = os.path.join(project_dir, self._locale_dir)
            os.makedirs(locale_dir, exist_ok=True)
            
            logger.info(f"Generating POT file in directory: {project_dir}")
            
            # Create catalog and extract messages
            catalog = self._create_catalog()
            
            # Extract messages from Python files
            for filename, lineno, message, comments, context in extract_from_dir(
                project_dir,
                method_map=[('**.py', 'python')],
                keywords=GETTEXT_KEYWORDS,
                comment_tags=('TRANSLATORS:',),
                strip_comment_tags=True,
                # NOTE the below doesn't actually work, it was an attempt to preserve the location
                # with line number and remove the format flags, but it doesn't work.
                # https://babel.pocoo.org/en/latest/messages.html is the relevant documentation,
                # from how they wrote it it's possible the options_map is purely for custom extractors.
                # options_map={
                #     '**.py': {
                #         'no_location': False,
                #         'include_lineno': True,
                #         'include_format_flags': False
                #     }
                # }
            ):
                catalog.add(message, None, [(filename, lineno)], auto_comments=comments, context=context)
            
            return self._write_pot_file(catalog, "default method")
                
        except Exception as e:
            logger.error(_("Error generating POT file: {0}").format(e))
            return False

    def set_babel_cfg_path(self, babel_cfg_path: str) -> bool:
        """Set the path to the babel.cfg file for this project.
        
        Args:
            babel_cfg_path (str): Path to the babel.cfg file
            
        Returns:
            bool: True if successful, False otherwise
        """
        if self.settings_manager:
            return self.settings_manager.save_project_setting(
                self._directory, 'babel_cfg_path', babel_cfg_path
            )
        return False

    def find_translatable_strings(self):
        """Find potential hardcoded strings in Python files that might need translation.
        
        This method scans Python files in the project directory for strings that:
        1. Are used in UI contexts (e.g., QLabel, QPushButton, setWindowTitle)
        2. Are not already wrapped in _() translation calls
        3. Contain actual text (not just symbols or empty strings)
        
        Returns:
            dict: A dictionary mapping filenames to lists of potential translatable strings
        """
        # Get the project root directory
        project_dir = self._get_project_root()
            
        # Patterns that suggest unwrapped UI text.
        # (?!_\() negative lookahead rejects arguments already inside _().
        ui_patterns = [
            r'QLabel\((?!_\()["\']([^"\']+)["\']\)',
            r'QPushButton\((?!_\()["\']([^"\']+)["\']\)',
            r'setWindowTitle\((?!_\()["\']([^"\']+)["\']\)',
            r'setText\((?!_\()["\']([^"\']+)["\']\)',
            r'setTitle\((?!_\()["\']([^"\']+)["\']\)',
            r'setPlaceholderText\((?!_\()["\']([^"\']+)["\']\)',
            r'QMessageBox\.(?:information|warning|critical|question)\([^,]+,(?!_\()["\']([^"\']+)["\']\s*,(?!_\()["\']([^"\']+)["\']\)',
            r'addTab\([^,]+,(?!_\()["\']([^"\']+)["\']\)',
        ]

        combined_pattern = '|'.join(ui_patterns)
        results = {}

        for root, _dirs, files in os.walk(project_dir):
            for file in files:
                if not file.endswith('.py'):
                    continue

                file_path = os.path.join(root, file)
                try:
                    with open(file_path, 'r', encoding='utf-8') as f:
                        content = f.read()

                    strings = []
                    for match in re.finditer(combined_pattern, content):
                        for string in (g for g in match.groups() if g):
                            # Skip strings that have no alphabetic content (symbols, numbers,
                            # punctuation-only placeholders like "-", "--", "×", "1.0").
                            if string.strip() and any(c.isalpha() for c in string):
                                strings.append(string)

                    if strings:
                        results[os.path.relpath(file_path, project_dir)] = strings

                except Exception as e:
                    logger.error(_("Error processing file {0}: {1}").format(
                        file_path,
                        e,
                    ))

        return results

    def check_translations_changed(self, include_stale_translations: bool = False) -> bool:
        """Check if translations actually changed by comparing current state with a backup.
        
        This method creates a backup of the current POT file, generates a new one,
        and compares the translation content to determine if there are actual changes
        (ignoring timestamps and line number changes).
        
        Args:
            include_stale_translations (bool): If True, consider stale translations
                (translations that exist in current but not in new) as changes.
                If False (default), only consider new or modified translations as changes.
                
        Returns:
            bool: True if translations changed, False otherwise
        """
        try:
            # Get current POT file path
            pot_file_path = self.get_pot_file_path()
            
            # Check if POT file exists
            if not Utils.exists_with_retry(pot_file_path):
                # No existing POT file, so any generation would be a change
                return True
                
            # Create backup of current POT file
            backup_pot_path = pot_file_path + ".backup"
            shutil.copy2(pot_file_path, backup_pot_path)
            
            # Store current translations for comparison
            current_translations = self.translations.copy()
            
            # Generate new POT file
            if not self.generate_pot_file():
                logger.error(_("Failed to generate POT file for comparison"))
                return True
            
            # Parse the new POT file
            new_results = self.manage_translations()
            if not new_results.action_successful:
                logger.error(_("Failed to parse newly generated POT file: {0}").format(
                    new_results.error_message,
                ))
                return True
            
            new_translations = self.translations

            # Compare the translation sets (keys are (context, msgid) for Python)
            new_keys = set(new_translations.keys())
            current_keys = set(current_translations.keys())

            # Check for new translations (in new but not in current)
            new_translations_only = new_keys - current_keys
            if new_translations_only:
                logger.debug(f"Found {len(new_translations_only)} new translations")
                return True

            # Check for stale translations (in current but not in new) if requested
            if include_stale_translations:
                stale_translations = current_keys - new_keys
                if stale_translations:
                    logger.debug(f"Found {len(stale_translations)} stale translations")
                    return True

            # Check if any existing translations have changed their content
            for key in current_keys:
                if key in new_keys:
                    new_group = new_translations[key]
                    current_group = current_translations[key]

                    # Compare actual translation values (not metadata)
                    if current_group.has_translation_changes(new_group):
                        logger.debug(f"Translation values changed for key '{key}'")
                        return True
            
            logger.debug("No actual translation content changes detected")
            return False
            
        except Exception as e:
            logger.error(_("Error checking translation changes: {0}").format(e))
            return True  # Assume changed if comparison fails
        finally:
            # Clean up backup file
            if 'backup_pot_path' in locals() and Utils.exists_with_retry(backup_pot_path):
                try:
                    os.remove(backup_pot_path)
                except Exception as e:
                    logger.warning(_("Failed to clean up backup file {0}: {1}").format(
                        backup_pot_path,
                        e,
                    ))

    def _find_python_i18n_tool(self, tool_name: str) -> str:
        """Find a valid Python i18n tool script.
        
        Args:
            tool_name (str): Name of the tool to find (e.g., 'pygettext.py' or 'msgfmt.py')
            
        Returns:
            str: Path to the tool if found, empty string if not found
        """
        python_version = f"Python{sys.version_info.major}{sys.version_info.minor}"
        possible_paths = [
            os.path.join(sys.prefix, "Tools", "i18n", tool_name),  # Current Python installation
            rf"C:\{python_version}\Tools\i18n\{tool_name}",        # Windows specific Python version
            rf"C:\Python310\Tools\i18n\{tool_name}",               # Hardcoded fallback
            tool_name                                              # Assume it's in PATH
        ]
        
        for tool_path in possible_paths:
            try:
                if os.path.exists(tool_path) or tool_path == tool_name:
                    logger.debug(f"Found {tool_name} at {tool_path}")
                    return tool_path
            except Exception as e:
                logger.debug(f"Failed to access {tool_name} at {tool_path}: {e}")
                continue
                
        logger.error(_("Could not find {0} installation").format(
            tool_name,
        ))
        return ""

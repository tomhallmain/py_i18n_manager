import os
from abc import ABC, abstractmethod
from datetime import datetime
from typing import Dict, Iterable, List, Optional, Set

from .project_rules import RULES_FILE_NAME, ProjectRules, load_project_rules
from .translation_group import TranslationGroup, TranslationKey
from .translation_manager_results import TranslationManagerResults, TranslationAction
from .invalid_translation_groups import InvalidTranslationGroups

class I18NManagerBase(ABC):
    """Abstract base class for i18n managers that defines the common interface.

    This class defines the contract that all project-specific i18n managers must implement.
    Each manager handles the specific requirements of their project type (Python, Ruby, etc.)
    while providing a consistent interface for the main application.

    Naming note: several abstract methods carry Python/gettext PO-file terminology from the
    application's origins (``get_pot_file_path``, ``get_po_file_path``, ``write_po_files``,
    ``generate_pot_file``).  All language managers implement these generically — Ruby returns
    YAML paths, Java returns ``.properties`` paths, and so on.  The names are legacy and do
    not imply the file format used by any specific manager.
    """
    
    def __init__(self, directory: str, locales: List[str] = None, intro_details: Dict = None, settings_manager = None):
        """Initialize the base i18n manager.
        
        Args:
            directory: Project directory path
            locales: List of locale codes
            intro_details: Project metadata
            settings_manager: Settings manager instance
        """
        self._directory = directory
        self.locales = locales[:] if locales else []
        self.translations: Dict[TranslationKey, TranslationGroup] = {}
        self.written_locales: Set[str] = set()
        self.pending_deleted_keys: Set[str] = set()
        self._plural_loss_allowed = False
        # Translation files the last load skipped because they could not be parsed.
        self.unreadable_files: List[str] = []
        self.intro_details = intro_details or {
            "first_author": "AUTHOR NAME <author@example.com>",
            "last_translator": "Translator Name <translator@example.com>",
            "application_name": "APPLICATION",
            "version": "1.0"
        }
        self.settings_manager = settings_manager
        self._locale_dir = self._detect_locale_directory()

    def queue_deleted_keys(self, keys: Iterable[TranslationKey | str]) -> None:
        """Queue translation keys that should be physically removed on write.

        A deleted message is not suggested as the former version of another one either.
        """
        keys = list(keys)
        for group in self.translations.values():
            if group.former is not None and group.former.key in keys:
                group.former = None
        for key in keys:
            key_str = key.msgid if hasattr(key, "msgid") else str(key)
            if key_str:
                self.pending_deleted_keys.add(key_str)

    def clear_queued_deleted_keys(self) -> None:
        """Clear queued translation-key deletions after successful persistence."""
        self.pending_deleted_keys.clear()

    def find_plural_entries(self, locales: Optional[Iterable[str]] = None) -> Dict[str, int]:
        """Files for ``locales`` (default: all) with plural forms, whose texts cannot be edited.

        Returns a mapping of file path to number of plural entries. Empty for formats whose
        write path has no such loss.
        """
        return {}

    def list_pot_domains(self) -> List[str]:
        """Names, without extension, of the project's POT files. Empty for formats without POT files."""
        return []

    def get_pot_domain(self) -> Optional[str]:
        """Name of the POT file whose catalog is managed; None for formats without POT files."""
        return None

    def set_pot_domain(self, domain: str) -> None:
        """Manage the catalog of another POT file. Changes in memory are dropped."""
        raise ValueError(f"Not a POT file of the project: {domain}")

    def get_pot_generation_error(self) -> Optional[str]:
        """Why the base file cannot be generated with the project's configuration, if so."""
        return None

    def create_results(self, action: TranslationAction) -> TranslationManagerResults:
        """Results for ``action`` with the state of the project's files."""
        return TranslationManagerResults.create(self._directory, action)

    def set_plural_loss_allowed(self, allowed: bool) -> None:
        """Record whether the user agreed to write files with plural forms; writes refuse otherwise."""
        self._plural_loss_allowed = allowed

    def get_quality_review_excluded_msgids(self) -> frozenset:
        """Msgids excluded from heuristic quality review for this project (see SettingsManager)."""
        if self.settings_manager:
            return frozenset(
                self.settings_manager.get_quality_review_excluded_msgids(self._directory)
            )
        return frozenset()

    def get_quality_review_script_ignore_patterns(self) -> tuple[str, ...]:
        """Regex patterns ignored by script-based quality/character-set checks for this project."""
        if self.settings_manager:
            return tuple(
                self.settings_manager.get_quality_review_script_ignore_patterns(
                    self._directory
                )
            )
        return tuple()

    def get_quality_review_use_builtin_exclusions(self) -> bool:
        """Whether built-in cognate/loanword allowlists are applied during identity checks."""
        if self.settings_manager:
            return self.settings_manager.get_quality_review_use_builtin_exclusions(
                self._directory
            )
        return True

    def get_quality_review_quote_style_overrides(self) -> dict:
        """Per-locale expected-quote-style overrides for this project (see SettingsManager)."""
        if self.settings_manager:
            return self.settings_manager.get_quality_review_quote_style_overrides(
                self._directory
            )
        return {}

    def get_project_rules_path(self) -> str:
        """Where the project's rules file is, or would be."""
        return os.path.join(self._directory, self._locale_dir, RULES_FILE_NAME)

    def load_project_rules(self) -> ProjectRules:
        """Read the project's rules file."""
        return load_project_rules(self.get_project_rules_path())

    def _total_locales_for_statistics(self, results: TranslationManagerResults) -> int:
        """How many locales to report on ``results`` (bundle managers use ``self.locales``)."""
        if self.locales:
            return len(self.locales)
        return len(results.locale_statuses)

    def _populate_translation_statistics(
        self,
        results: TranslationManagerResults,
        action: TranslationAction,
    ) -> None:
        """Set ``total_strings``, ``total_locales``, and either quality findings or invalid groups."""
        if not self.translations:
            return
        results.total_strings = len(self.translations)
        results.total_locales = self._total_locales_for_statistics(results)
        rules = self.load_project_rules()
        results.project_rule_errors = list(rules.errors)
        for group in self.translations.values():
            group.project_rules = rules
        if action == TranslationAction.QUALITY_REVIEW:
            from i18n.translation_quality_review import collect_project_quality_findings

            results.quality_findings = collect_project_quality_findings(
                self.translations,
                self.locales,
                self.default_locale,
                self.get_quality_review_excluded_msgids(),
                self.get_quality_review_script_ignore_patterns(),
                use_builtin_exclusions=self.get_quality_review_use_builtin_exclusions(),
                quote_style_overrides=self.get_quality_review_quote_style_overrides(),
                rules=rules,
            )
        else:
            results.invalid_groups = self.get_invalid_translations()

    def apply_latest_translation_file_mtime(self, results: TranslationManagerResults) -> None:
        """Set ``results.latest_translation_file_mtime`` from :meth:`list_translation_file_paths` mtimes."""
        paths = self.list_translation_file_paths()
        if not paths:
            results.latest_translation_file_mtime = None
            return
        mtimes: list[float] = []
        for p in paths:
            try:
                mtimes.append(os.path.getmtime(p))
            except OSError:
                continue
        if not mtimes:
            results.latest_translation_file_mtime = None
        else:
            results.latest_translation_file_mtime = datetime.fromtimestamp(max(mtimes))

    @property
    @abstractmethod
    def default_locale(self) -> str:
        """Get the default locale for this project.
        
        Returns:
            str: Project-specific default locale if available, otherwise global default
        """
        pass
    
    @abstractmethod
    def _detect_locale_directory(self) -> str:
        """Detect which directory structure is being used (locale or locales).
        
        Returns:
            str: The name of the locale directory being used ('locale' or 'locales')
        """
        pass
    
    @abstractmethod
    def set_directory(self, directory: str):
        """Set a new project directory and reset translation state.
        
        Args:
            directory: The new project directory path
        """
        pass
    
    @abstractmethod
    def manage_translations(self, action: TranslationAction = TranslationAction.CHECK_STATUS, 
                          modified_locales: Set[str] = None) -> TranslationManagerResults:
        """Manage translations based on the specified action.
        
        Args:
            action: The action to perform
            modified_locales: Set of locales that have been modified and need updating
            
        Returns:
            TranslationManagerResults: Results of the translation management operation
        """
        pass
    
    @abstractmethod
    def get_po_file_path(self, locale: str) -> str:
        """Get the path to the PO file for a specific locale.
        
        Args:
            locale: Locale code
            
        Returns:
            str: Path to the PO file
        """
        pass
    
    @abstractmethod
    def get_pot_file_path(self) -> str:
        """Get the path to the POT file for this project.
        
        Returns:
            str: Path to the POT file
        """
        pass
    
    @abstractmethod
    def generate_pot_file(self) -> bool:
        """Generate the source translation file (POT for gettext, etc.).
        
        Returns:
            bool: True if successful, False otherwise
        """
        pass
    
    @abstractmethod
    def create_mo_files(self, results: TranslationManagerResults):
        """Create compiled translation files (MO files for gettext, etc.).
        
        Args:
            results: Results object to track failures
        """
        pass
    
    @abstractmethod
    def write_po_files(self, modified_locales: Set[str], results: TranslationManagerResults):
        """Write translation files for modified locales.
        
        Args:
            modified_locales: Set of locales to update
            results: Results object to track failures
        """
        pass

    @abstractmethod
    def list_translation_file_paths(self) -> List[str]:
        """Absolute paths to all translation files for this project (for latest-mtime display)."""
        pass

    
    @abstractmethod
    def find_translatable_strings(self) -> Dict[str, List[str]]:
        """Find potential hardcoded strings that might need translation.
        
        Returns:
            dict: A dictionary mapping filenames to lists of potential translatable strings
        """
        pass
    
    @abstractmethod
    def check_translations_changed(self, include_stale_translations: bool = False) -> bool:
        """Check if translations actually changed by comparing current state with a backup.
        
        Args:
            include_stale_translations: If True, consider stale translations as changes
            
        Returns:
            bool: True if translations changed, False otherwise
        """
        pass
    
    # Common utility methods that can be shared
    def get_invalid_translations(self) -> InvalidTranslationGroups:
        """Calculate invalid translations and return them in a structured format.
        
        Returns:
            InvalidTranslationGroups: Container with all types of invalid translations found
        """
        invalid_groups = InvalidTranslationGroups()

        character_set_ignore_patterns = self.get_quality_review_script_ignore_patterns()
        for key, group in self.translations.items():
            if not group.is_in_base:
                # Only report not_in_base if we haven't written to all locales yet
                if not self.written_locales.issuperset(self.locales):
                    invalid_groups.not_in_base.append(key)
            else:
                # Check for missing translations
                missing_locales = group.get_missing_locales(self.locales)
                if missing_locales:
                    invalid_groups.missing_locale_groups.append((key, missing_locales))

                # Check for invalid unicode
                invalid_unicode_locales = group.get_invalid_unicode_locales()
                if invalid_unicode_locales:
                    invalid_groups.invalid_unicode_locale_groups.append((key, invalid_unicode_locales))

                # Check for invalid indices
                invalid_index_locales = group.get_invalid_index_locales()
                if invalid_index_locales:
                    invalid_groups.invalid_index_locale_groups.append((key, invalid_index_locales))

                # Check for invalid braces
                invalid_brace_locales = group.get_invalid_brace_locales()
                if invalid_brace_locales:
                    invalid_groups.invalid_brace_locale_groups.append((key, invalid_brace_locales))

                # Check for invalid leading spaces
                invalid_space_locales = group.get_invalid_leading_space_locales()
                if invalid_space_locales:
                    invalid_groups.invalid_leading_space_locale_groups.append((key, invalid_space_locales))

                # Check for invalid newlines
                invalid_newline_locales = group.get_invalid_newline_locales()
                if invalid_newline_locales:
                    invalid_groups.invalid_newline_locale_groups.append((key, invalid_newline_locales))

                # Check for character-set mismatches relative to locale expectations.
                invalid_character_set_locales = group.get_invalid_character_set_locales(
                    ignore_patterns=character_set_ignore_patterns
                )
                if invalid_character_set_locales:
                    invalid_groups.invalid_character_set_locale_groups.append((key, invalid_character_set_locales))

                other_error_locales = group.get_other_error_locales()
                if other_error_locales:
                    invalid_groups.other_error_locale_groups.append((key, other_error_locales))

        return invalid_groups

    def fix_invalid_translations(self) -> bool:
        """Fix invalid translations in memory.
        
        Returns:
            bool: True if any fixes were applied, False otherwise
        """
        invalid_groups = self.get_invalid_translations()
        fixes_applied = False
        
        # Fix invalid unicode
        for key, invalid_locales in invalid_groups.invalid_unicode_locale_groups:
            self.translations[key].fix_ensure_encoded_unicode(invalid_locales)
            fixes_applied = True

        # Before the outer whitespace, so that a literal "\n" at the start or end counts as such.
        for key, group in self.translations.items():
            if group.fix_invalid_explicit_newlines(self.default_locale):
                fixes_applied = True

        # Spaces in place of outer newlines are only found by the newline check.
        for key, invalid_locales in (
            *invalid_groups.invalid_leading_space_locale_groups, *invalid_groups.invalid_newline_locale_groups
        ):
            if self.translations[key].fix_leading_and_trailing_spaces(invalid_locales):
                fixes_applied = True

        return fixes_applied

    def print_invalid_translations(self):
        """Print invalid translations to the console."""
        invalid_groups = self.get_invalid_translations()
        one_invalid_translation_found = False
        
        for key in invalid_groups.not_in_base:
            print(f"Not in base: \"{key}\"")
            one_invalid_translation_found = True

        for key, missing_locales in invalid_groups.missing_locale_groups:
            print(f"Missing translations: \"{key}\"")
            found_locales = list(set(self.locales) - set(missing_locales))
            if len(found_locales) > 0:
                print(f"Missing in locales: {missing_locales} - Found in locales: {found_locales}")
            else:
                print("Missing in ALL locales.")
            one_invalid_translation_found = True

        for key, invalid_locales in invalid_groups.invalid_unicode_locale_groups:
            print(f"Invalid unicode: \"{key}\" in locales: {invalid_locales}")
            one_invalid_translation_found = True

        for key, invalid_locales in invalid_groups.invalid_index_locale_groups:
            print(f"Invalid indices: \"{key}\" in locales: {invalid_locales}")
            one_invalid_translation_found = True
            
        for key, invalid_locales in invalid_groups.invalid_brace_locale_groups:
            print(f"Invalid braces: \"{key}\" in locales: {invalid_locales}")
            one_invalid_translation_found = True
            
        for key, invalid_locales in invalid_groups.invalid_leading_space_locale_groups:
            print(f"Invalid leading/trailing spaces: \"{key}\" in locales: {invalid_locales}")
            one_invalid_translation_found = True
            
        for key, invalid_locales in invalid_groups.invalid_newline_locale_groups:
            print(f"Invalid newlines: \"{key}\" in locales: {invalid_locales}")
            one_invalid_translation_found = True

        for key, invalid_locales in invalid_groups.invalid_character_set_locale_groups:
            print(f"Invalid character set: \"{key}\" in locales: {invalid_locales}")
            one_invalid_translation_found = True

        for key, invalid_locales in invalid_groups.other_error_locale_groups:
            print(f"Other errors: \"{key}\" in locales: {invalid_locales}")
            one_invalid_translation_found = True

        if not one_invalid_translation_found:
            print("No invalid translations found.")

    def print_translations(self):
        """Print all translations to the console."""
        for key, group in self.translations.items():
            print(key)
            for locale, msgstr in group.values.items():
                print(f"\t{locale}: {msgstr}")
            print()

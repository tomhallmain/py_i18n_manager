import os
from typing import Dict, Iterable, Optional, Set

from utils.globals import ProjectType
from utils.project_detector import ProjectDetector
from utils.logging_setup import get_logger

from .i18n_manager_base import I18NManagerBase
from .translation_manager_results import TranslationAction, TranslationManagerResults
from .translation_group import TranslationGroup, TranslationKey
from .python.python_i18n_manager import PythonI18NManager
from .ruby.ruby_i18n_manager import RubyI18NManager
from .java.java_i18n_manager import JavaI18NManager
from .javascript.javascript_i18n_manager import JavaScriptI18NManager
from utils.translations import _

logger = get_logger("i18n_manager")

class I18NManager(I18NManagerBase):
    """Main i18n manager that delegates to project-specific managers.
    
    This class acts as a factory and adapter, automatically detecting the project type
    and delegating to the appropriate project-specific manager (Python, Ruby, etc.).

    TODO: Add support for additional file formats:
    - Java properties files (.properties)
    - JavaScript common i18n formats:
      * JSON format (e.g., react-i18next)
      * YAML format
      * ICU MessageFormat
      * Angular i18n XLIFF format
    """
    
    def __init__(self, directory, locales=None, intro_details=None, settings_manager=None, project_type=None):
        """Initialize the main i18n manager.
        
        Args:
            directory: Project directory path
            locales: List of locale codes
            intro_details: Project metadata
            settings_manager: Settings manager instance
            project_type: Explicit project type (if None, will auto-detect)
        """
        self._directory = directory
        self.settings_manager = settings_manager
        
        # Detect project type if not provided
        if project_type is None:
            project_type = self._detect_project_type()
        
        # Store the project type for comparison when directory changes
        self._project_type = project_type
        
        # Create the appropriate project-specific manager
        self._manager = self._create_manager(project_type, directory, locales, intro_details, settings_manager)
        
        # Delegate all attributes to the underlying manager
        self._delegate_attributes()
    
    def _detect_project_type(self) -> ProjectType:
        """Detect the project type for this directory.
        
        Returns:
            ProjectType: The detected project type
        """
        # First check if we have a saved project type
        if self.settings_manager:
            saved_type = self.settings_manager.get_project_type(self._directory)
            if saved_type:
                try:
                    return ProjectType(saved_type)
                except ValueError:
                    logger.warning(_("Invalid saved project type: {0}").format(
                        saved_type,
                    ))
        
        # Auto-detect project type
        detected_type = ProjectDetector.detect_project_type(self._directory)
        if detected_type:
            # Save the detected type for future use
            if self.settings_manager:
                self.settings_manager.save_project_type(self._directory, detected_type.value)
            return detected_type
        
        # Default to Python if detection fails
        logger.warning(_("Could not detect project type for {0}, defaulting to Python").format(
            self._directory,
        ))
        if self.settings_manager:
            self.settings_manager.save_project_type(self._directory, ProjectType.PYTHON.value)
        return ProjectType.PYTHON
    
    def _create_manager(self, project_type: ProjectType, directory: str, locales, intro_details, settings_manager):
        """Create the appropriate project-specific manager.
        
        Args:
            project_type: The project type
            directory: Project directory
            locales: List of locales
            intro_details: Project metadata
            settings_manager: Settings manager
            
        Returns:
            I18NManagerBase: The appropriate manager instance
        """
        if project_type == ProjectType.PYTHON:
            logger.info(f"Creating Python i18n manager for {directory}")
            return PythonI18NManager(directory, locales, intro_details, settings_manager)
        elif project_type == ProjectType.RUBY:
            logger.info(f"Creating Ruby i18n manager for {directory}")
            return RubyI18NManager(directory, locales, intro_details, settings_manager)
        elif project_type == ProjectType.JAVA:
            logger.info(f"Creating Java i18n manager for {directory}")
            return JavaI18NManager(directory, locales, intro_details, settings_manager)
        elif project_type == ProjectType.JAVASCRIPT:
            logger.info(f"Creating JavaScript i18n manager for {directory}")
            return JavaScriptI18NManager(directory, locales, intro_details, settings_manager)
        else:
            raise ValueError(f"Unsupported project type: {project_type}")
    
    def _delegate_attributes(self):
        """Delegate all attributes to the underlying manager."""
        # Delegate all the main attributes
        # Note: locales, translations, and written_locales are dynamic and change
        # during manage_translations(), so we use properties or __getattr__ for those
        self.intro_details = self._manager.intro_details
        self._locale_dir = self._manager._locale_dir
    
    @property
    def locales(self) -> list:
        """Get locales from the underlying manager."""
        return getattr(self._manager, 'locales', [])
    
    @property
    def translations(self) -> Dict[TranslationKey, TranslationGroup]:
        """Get translations from the underlying manager."""
        return getattr(self._manager, 'translations', {})
    
    @property
    def written_locales(self) -> Set[str]:
        """Get written locales from the underlying manager."""
        return getattr(self._manager, 'written_locales', set())
    
    @property
    def default_locale(self) -> str:
        """Get the default locale for this project."""
        return self._manager.default_locale
    
    def _detect_locale_directory(self) -> str:
        """Detect which directory structure is being used."""
        return self._manager._detect_locale_directory()
    
    def set_directory(self, directory: str):
        """Set a new project directory and reset translation state.
        
        If the new directory has a different project type, the manager will be recreated.
        """
        self._directory = directory
        
        # Detect project type for the new directory
        new_project_type = self._detect_project_type()
        
        # If project type changed, recreate the manager
        if new_project_type != self._project_type:
            logger.info(_("Project type changed from {0} to {1}, recreating manager").format(
                self._project_type.value,
                new_project_type.value,
            ))
            self._project_type = new_project_type
            # Keep intro metadata, but do not carry locales across projects.
            # Reusing locales here can leak stale locales from the previously loaded
            # project (especially when switching project types) and produce false
            # outstanding/missing-locale results in the UI.
            intro_details = getattr(self._manager, 'intro_details', None)
            self._manager = self._create_manager(
                new_project_type,
                directory,
                None,
                intro_details,
                self.settings_manager,
            )
        else:
            # Same project type, just update the directory
            self._manager.set_directory(directory)
        
        self._delegate_attributes()
    
    def manage_translations(self, action: TranslationAction = TranslationAction.CHECK_STATUS, modified_locales=None):
        """Manage translations based on the specified action."""
        if action is None:
            action = TranslationAction.CHECK_STATUS
        result = self._manager.manage_translations(action, modified_locales)
        # Refresh delegated attributes after manage_translations may have updated them
        # (locales, translations, written_locales are now properties, so they're always current)
        return result
    
    def get_po_file_path(self, locale: str) -> str:
        """Get the path to the PO file for a specific locale."""
        return self._manager.get_po_file_path(locale)
    
    def get_pot_file_path(self) -> str:
        """Get the path to the POT file for this project."""
        return self._manager.get_pot_file_path()
    
    def list_pot_domains(self) -> list[str]:
        """Names of the project's POT files; empty for formats without POT files."""
        return self._manager.list_pot_domains()

    def get_pot_domain(self) -> Optional[str]:
        """Name of the POT file whose catalog is managed."""
        return self._manager.get_pot_domain()

    def set_pot_domain(self, domain: str) -> None:
        """Manage the catalog of another POT file. Changes in memory are dropped."""
        self._manager.set_pot_domain(domain)

    def get_pot_generation_error(self) -> Optional[str]:
        """Why the base file cannot be generated with the project's configuration, if so."""
        return self._manager.get_pot_generation_error()

    def create_results(self, action: TranslationAction) -> TranslationManagerResults:
        """Results for ``action`` with the state of the project's files."""
        return self._manager.create_results(action)
    
    def generate_pot_file(self) -> bool:
        """Generate the source translation file."""
        return self._manager.generate_pot_file()

    def get_last_generate_base_error(self) -> Optional[str]:
        """Last error from generate_pot_file(), if the backend set one (e.g. Ruby i18n-tasks)."""
        return getattr(self._manager, "_last_generate_base_error", None)
    
    def create_mo_files(self, results):
        """Create compiled translation files."""
        return self._manager.create_mo_files(results)
    
    def write_po_files(self, modified_locales, results):
        """Write translation files for modified locales."""
        return self._manager.write_po_files(modified_locales, results)
    
    def find_plural_entries(self, locales: Optional[Iterable[str]] = None) -> Dict[str, int]:
        """Files with plural forms, whose texts cannot be edited, with their number of plural entries."""
        return self._manager.find_plural_entries(locales)
    
    def set_plural_loss_allowed(self, allowed: bool) -> None:
        """Record whether the user agreed to write files with plural forms."""
        self._manager.set_plural_loss_allowed(allowed)
    
    def get_invalid_translations(self):
        """Calculate invalid translations and return them in a structured format."""
        return self._manager.get_invalid_translations()
    
    def fix_invalid_translations(self) -> bool:
        """Fix invalid translations in memory."""
        return self._manager.fix_invalid_translations()
    
    def find_translatable_strings(self):
        """Find potential hardcoded strings that might need translation."""
        return self._manager.find_translatable_strings()
    
    def check_translations_changed(self, include_stale_translations: bool = False) -> bool:
        """Check if translations actually changed by comparing current state with a backup."""
        return self._manager.check_translations_changed(include_stale_translations)

    def list_translation_file_paths(self) -> list[str]:
        """Paths to translation files for the active project-type manager."""
        return self._manager.list_translation_file_paths()
    
    # Delegate all other methods to the underlying manager
    def __getattr__(self, name):
        """Delegate any other attributes to the underlying manager."""
        return getattr(self._manager, name)

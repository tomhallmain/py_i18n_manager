import json
import os
from pathlib import Path

from utils.app_paths import CONFIG_DIR_ENV, env_override, resource_path, user_data_path
from utils.logging_setup import get_logger
from utils.utils import Utils
from utils.translations import _

logger = get_logger("config")

# Defaults of earlier versions, by dotted key. User config files can contain a copy of
# every default, so a stored former default is dropped on load and the current default
# applies. A default that is changed has to be added here; the former value can then no
# longer be chosen in the user config.
FORMER_DEFAULTS = {
    "ui.recent_projects.max_items": (10,),
}


class ConfigManager:
    def __init__(self):
        # The defaults are bundled and read-only; the override and config_dir
        # apply to the user's config only.
        self.default_config_path = Path(resource_path("configs", "default_config.json"))
        override_dir = env_override(CONFIG_DIR_ENV)
        self.config_dir = Path(override_dir) if override_dir else Path(user_data_path("configs"))
        self.user_config_path = self.config_dir / "user_config.json"
        self.config = self.load_config()
        
        # Set default language if not specified or invalid
        current_locale = self.get('translation.default_locale')
        if not current_locale or not isinstance(current_locale, str) or len(current_locale) < 2:
            system_locale = Utils.get_default_user_language()
            if system_locale:
                self.set('translation.default_locale', system_locale)
                logger.info(_("Using system language '{0}' as default locale").format(
                    system_locale,
                ))
        
    def load_config(self):
        """Load configuration from files, merging user config with defaults."""
        # Load default config
        default_config = {}
        if self.default_config_path.exists():
            try:
                with open(self.default_config_path, 'r') as f:
                    default_config = json.load(f)
            except Exception as e:
                logger.warning(_("Could not load default config: {0}").format(e))
        
        # Load user config if it exists
        user_config = {}
        if self.user_config_path.exists():
            try:
                with open(self.user_config_path, 'r') as f:
                    user_config = json.load(f)
            except Exception as e:
                logger.warning(_("Could not load user config: {0}").format(e))
        
        self._drop_former_defaults(user_config)
        self.default_config = default_config
        self.user_config = user_config

        # Merge configs, user config takes precedence
        return self.merge_configs(default_config, user_config)

    @staticmethod
    def _drop_former_defaults(user_config):
        """Remove values that are a copy of an earlier version's default (FORMER_DEFAULTS)."""
        for key, former_values in FORMER_DEFAULTS.items():
            *parents, last = key.split('.')
            current = user_config
            for k in parents:
                current = current.get(k) if isinstance(current, dict) else None
            if isinstance(current, dict) and current.get(last) in former_values:
                del current[last]
    
    def merge_configs(self, default, user):
        """Recursively merge user config with default config."""
        merged = default.copy()
        
        for key, value in user.items():
            if key in merged and isinstance(merged[key], dict) and isinstance(value, dict):
                merged[key] = self.merge_configs(merged[key], value)
            else:
                merged[key] = value
                
        return merged
    
    def save_user_config(self, config):
        """Save user configuration to file."""
        try:
            self.config_dir.mkdir(parents=True, exist_ok=True)
            with open(self.user_config_path, 'w') as f:
                json.dump(config, f, indent=4)
            self.config = self.load_config()  # Reload config
            return True
        except Exception as e:
            logger.error(_("Error saving user config: {0}").format(e))
            return False
    
    def get(self, key, default=None):
        """Get a configuration value using dot notation."""
        try:
            value = self.config
            for k in key.split('.'):
                value = value[k]
            return value
        except (KeyError, TypeError):
            return default
    
    def set(self, key, value):
        """Set a configuration value using dot notation.

        Only the user's own values are written: a stored copy of the defaults would keep
        later changes of them from taking effect.
        """
        keys = key.split('.')
        current = self.user_config
        
        # Navigate to the correct nested location
        for k in keys[:-1]:
            if k not in current:
                current[k] = {}
            current = current[k]
            
        current[keys[-1]] = value
        # Applies for this session even if saving fails.
        self.config = self.merge_configs(self.default_config, self.user_config)
        return self.save_user_config(self.user_config)

    def remove(self, key):
        """Remove a value using dot notation, so that its default applies again."""
        *parents, last = key.split('.')
        current = self.user_config
        for k in parents:
            current = current.get(k)
            if not isinstance(current, dict):
                return True
        if last not in current:
            return True
        del current[last]
        self.config = self.merge_configs(self.default_config, self.user_config)
        return self.save_user_config(self.user_config)


# Single shared instance; all config reads/writes go through this.
config_manager = ConfigManager()

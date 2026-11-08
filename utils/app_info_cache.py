import json
import os
import shutil
import threading

from lib.position_data import PositionData
from utils.app_paths import APP_INFO_CACHE_PATH_ENV, env_override, user_data_path
from utils.logging_setup import get_logger
from utils.runner_app_config import RunnerAppConfig
from utils.translations import _

logger = get_logger(__name__)


class AppInfoCache:
    # TODO: Move all SettingsManager functionality to this class
    FILE_NAME = "app_info_cache.json"
    # Set by __init__: the override, or FILE_NAME in the app data dir.
    JSON_LOC = None
    INFO_KEY = "info"
    NUM_BACKUPS = 4  # Number of backup files to maintain

    def __init__(self):
        json_loc = env_override(APP_INFO_CACHE_PATH_ENV) or user_data_path(AppInfoCache.FILE_NAME)
        # Both class-level and instance-level path follow it (tests reload the module).
        AppInfoCache.JSON_LOC = json_loc
        self.JSON_LOC = json_loc
        self._lock = threading.RLock()
        self._cache = {AppInfoCache.INFO_KEY: {}}
        self.load()
        self.validate()

    def wipe_instance(self):
        self._cache = {AppInfoCache.INFO_KEY: {}}

    def store(self):
        with self._lock:
            try:
                os.makedirs(os.path.dirname(AppInfoCache.JSON_LOC), exist_ok=True)
                with open(AppInfoCache.JSON_LOC, "w", encoding="utf-8") as f:
                    json.dump(self._cache, f, ensure_ascii=False, indent=2)
            except Exception as e:
                logger.error(_("Error storing cache: {0}").format(e))
                raise e

    def load(self):
        with self._lock:
            try:
                cache_paths = [self.JSON_LOC] + self._get_backup_paths()
                any_exist = any(os.path.exists(path) for path in cache_paths)
                if not any_exist:
                    logger.info(f"No cache file found at {AppInfoCache.JSON_LOC}, creating new cache")
                    return

                for path in cache_paths:
                    if os.path.exists(path):
                        try:
                            with open(path, "r", encoding="utf-8") as f:
                                self._cache = json.load(f)
                            if path == self.JSON_LOC:
                                message = f"Loaded cache from {self.JSON_LOC}"
                                rotated_count = self._rotate_backups()
                                if rotated_count > 0:
                                    message += f", rotated {rotated_count} backups"
                                logger.info(message)
                            else:
                                logger.warning(_("Loaded cache from backup: {0}").format(
                                    path,
                                ))
                            return
                        except Exception as e:
                            logger.error(_("Failed to load cache from {0}: {1}").format(
                                path,
                                e,
                            ))
                            continue
                # If we get here, all attempts failed (but at least one file existed)
                raise Exception(f"Failed to load cache from all locations: {cache_paths}")
            except FileNotFoundError:
                pass

    def validate(self):
        with self._lock:
            return True

    def set(self, key, value):
        with self._lock:
            if AppInfoCache.INFO_KEY not in self._cache:
                self._cache[AppInfoCache.INFO_KEY] = {}
            self._cache[AppInfoCache.INFO_KEY][key] = value

    def get(self, key, default_val=None):
        with self._lock:
            if AppInfoCache.INFO_KEY not in self._cache or key not in self._cache[AppInfoCache.INFO_KEY]:
                return default_val
            return self._cache[AppInfoCache.INFO_KEY][key]

    def set_display_position(self, master):
        """Store the main window's display position and size."""
        self.set("display_position", PositionData.from_master(master).to_dict())

    def set_virtual_screen_info(self, master):
        """Store the virtual screen information."""
        try:
            self.set("virtual_screen_info", PositionData.from_master_virtual_screen(master).to_dict())
        except Exception as e:
            logger.warning(f"Failed to store virtual screen info: {e}")

    def get_virtual_screen_info(self):
        """Get the cached virtual screen info, returns None if not set or invalid."""
        virtual_screen_data = self.get("virtual_screen_info")
        if not virtual_screen_data:
            return None
        return PositionData.from_dict(virtual_screen_data)

    def get_display_position(self):
        """Get the cached display position, returns None if not set or invalid."""
        position_data = self.get("display_position")
        if not position_data:
            return None
        return PositionData.from_dict(position_data)

    def export_as_json(self, json_path=None):
        """Export the current cache as a JSON file (not encrypted)."""
        if json_path is None:
            json_path = AppInfoCache.JSON_LOC
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(self._cache, f, ensure_ascii=False, indent=2)
        return json_path

    def _get_backup_paths(self):
        """Get list of backup file paths in order of preference"""
        backup_paths = []
        for i in range(1, self.NUM_BACKUPS + 1):
            index = "" if i == 1 else f"{i}"
            path = f"{self.JSON_LOC}.bak{index}"
            backup_paths.append(path)
        return backup_paths

    def _rotate_backups(self):
        """Rotate backup files: move each backup to the next position, oldest gets overwritten"""
        backup_paths = self._get_backup_paths()
        rotated_count = 0
        
        # Remove the oldest backup if it exists
        if os.path.exists(backup_paths[-1]):
            os.remove(backup_paths[-1])
        
        # Shift backups: move each backup to the next position
        for i in range(len(backup_paths) - 1, 0, -1):
            if os.path.exists(backup_paths[i - 1]):
                shutil.copy2(backup_paths[i - 1], backup_paths[i])
                rotated_count += 1
        
        # Copy main cache to first backup position
        shutil.copy2(self.JSON_LOC, backup_paths[0])
        
        return rotated_count

app_info_cache = AppInfoCache()

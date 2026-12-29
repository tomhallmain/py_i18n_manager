"""Lets a process work with copies of the user's settings and config."""

import json
import os
import shutil
from pathlib import Path

from utils.app_paths import CONFIG_DIR_ENV, SETTINGS_PATH_ENV, app_data_dir, env_override

USER_CONFIG_NAME = "user_config.json"


def find_user_files() -> dict[str, Path]:
    """The settings and the config file in use, which need not exist, by override variable."""
    data_dir = Path(app_data_dir())
    return {
        SETTINGS_PATH_ENV: Path(env_override(SETTINGS_PATH_ENV) or data_dir / "settings.json"),
        CONFIG_DIR_ENV: Path(env_override(CONFIG_DIR_ENV) or data_dir / "configs") / USER_CONFIG_NAME,
    }


def copy_user_files(user_files: dict[str, Path]) -> None:
    """Copy the files to where the override variables point; to be called before app imports."""
    targets = {
        SETTINGS_PATH_ENV: Path(os.environ[SETTINGS_PATH_ENV]),
        CONFIG_DIR_ENV: Path(os.environ[CONFIG_DIR_ENV]) / USER_CONFIG_NAME,
    }
    for name, source in user_files.items():
        if source.is_file():
            targets[name].parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(source, targets[name])


def stored_project_path(project: str) -> str:
    """Spelling of the project path that the app's settings use, so that its overrides are found."""
    path = os.path.abspath(project)
    try:
        stored = json.loads(Path(os.environ[SETTINGS_PATH_ENV]).read_text(encoding="utf-8"))
        candidates = list(stored.get("project_settings", {}))
    except (OSError, ValueError, AttributeError):
        candidates = []
    wanted = os.path.normcase(path)
    return next((p for p in candidates if os.path.normcase(os.path.abspath(p)) == wanted), path)

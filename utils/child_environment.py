"""The user's environment for external tools, in a process that has redirected its own."""

import os
from typing import Dict, Iterable, Optional

_user_values: Dict[str, Optional[str]] = {}


def remember_user_values(names: Iterable[str]) -> None:
    """Keep the present values of variables that the process is about to change for itself."""
    _user_values.update((name, os.environ.get(name)) for name in names)


def user_environment() -> Dict[str, str]:
    """A copy of the environment in which the remembered variables have the user's values."""
    environment = os.environ.copy()
    for name, value in _user_values.items():
        environment.pop(name, None)
        if value is not None:
            environment[name] = value
    return environment

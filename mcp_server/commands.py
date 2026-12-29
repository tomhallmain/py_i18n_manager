"""Runs commands of ``cli.py`` as child processes."""

import json
import os
import subprocess
import sys
from typing import Any, Dict, Optional, Sequence

import anyio

from cli_commands import EXIT_FINDINGS, EXIT_OK
from utils.app_paths import resource_path
from utils.subprocess_flags import NO_CONSOLE_WINDOW

READ_TIMEOUT_SECONDS = 120
# i18n-tasks runs twice, for up to 600 seconds each.
SYNC_TIMEOUT_SECONDS = 1300
MAX_ERROR_LINES = 20


class CommandFailed(Exception):
    """A command gave no result; the message is for the client."""


def options(**values: Any) -> list[str]:
    """``--name=value`` for each value that is set, in a list once per item, and ``--name`` for True.

    In this form no value reads as an option.
    """
    result = []
    for name, value in values.items():
        option = f"--{name.replace('_', '-')}"
        if isinstance(value, bool):
            result += [option] if value else []
            continue
        for item in value if isinstance(value, (list, tuple)) else [value]:
            if item is not None:
                result.append(f"{option}={item}")
    return result


async def run_command(
    command: str, arguments: Sequence[str], *, timeout: Optional[float] = READ_TIMEOUT_SECONDS,
    content: Optional[bytes] = None, finish: bool = False,
) -> Dict[str, Any]:
    """The JSON result of a command, which gets *content* as its standard input.

    Ends the process on a timeout or when the call is cancelled. With *finish*, a cancelled call
    waits for the process: ended in the middle of a write, it could leave an incomplete file.
    """
    argv = [sys.executable, resource_path("cli.py"), command, "--format=json", *arguments]
    # Messages and descriptions are part of the tool results, which are in English.
    env = {**os.environ, "LANG": "en_US.UTF-8"}
    standard_input = {"stdin": subprocess.DEVNULL} if content is None else {"input": content}
    try:
        with anyio.fail_after(timeout, shield=finish):
            process = await anyio.run_process(
                argv, **standard_input, check=False, env=env, cwd=resource_path(),
                creationflags=NO_CONSOLE_WINDOW,
            )
    except TimeoutError as e:
        raise CommandFailed(f"The command took longer than {timeout:g} seconds.") from e
    result = _parse(process.stdout) if process.returncode in (EXIT_OK, EXIT_FINDINGS) else None
    if result is None:
        lines = process.stderr.decode("utf-8", "replace").strip().splitlines()
        raise CommandFailed("\n".join(lines[-MAX_ERROR_LINES:]) or f"Exit code {process.returncode}")
    return result


def _parse(output: bytes) -> Optional[Dict[str, Any]]:
    try:
        return json.loads(output)
    except ValueError:
        # An interpreter that fails to start also ends with 1.
        return None

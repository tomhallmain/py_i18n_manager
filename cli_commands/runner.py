"""Runs a command apart from the user's settings, config and logs.

App modules resolve those paths as they load, so they are imported only after the paths point
to a temporary directory.
"""

import argparse
import contextlib
import logging
import os
import shutil
import sys

from cli_commands import EXIT_FAILED, CommandError
from utils.child_environment import remember_user_values
from utils.settings_copy import copy_user_files, find_user_files
from utils.smoke_test import SCRATCH_DIR_ENV, isolate_environment, smoke_test_environment

APP_SETTINGS_OPTION = "--app-settings"
SERVER_COMMAND = "mcp"
SYNC_COMMAND = "sync-base"


def main(argv=None):
    """Run the command named by the arguments; returns the exit code."""
    argv = sys.argv[1:] if argv is None else argv
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    if argv[:1] == [SERVER_COMMAND]:
        from cli_commands import serve

        return serve.main(argv[1:])
    os.environ.pop(SCRATCH_DIR_ENV, None)
    user_files = find_user_files()
    remember_user_values(smoke_test_environment(""))
    scratch = isolate_environment()
    logging.disable(logging.INFO)
    stdout = sys.stdout
    try:
        # Before the full parser, whose modules load the config.
        if _wants_app_settings(argv):
            copy_user_files(user_files)
        from cli_commands.parser import parse_args

        args = parse_args(argv)
        # Helpers that print() would mix their text into the result.
        with contextlib.redirect_stdout(sys.stderr):
            output, exit_code = args.run(args)
        stdout.write(output if output.endswith("\n") or not output else output + "\n")
        return exit_code
    except Exception as e:
        # An uncaught exception would end with 1, the code for findings.
        print(e if isinstance(e, CommandError) else f"{type(e).__name__}: {e}", file=sys.stderr)
        return EXIT_FAILED
    finally:
        logging.shutdown()
        shutil.rmtree(scratch, ignore_errors=True)


def _wants_app_settings(argv):
    if argv[:1] == [SYNC_COMMAND]:
        return True
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument(APP_SETTINGS_OPTION, action="store_true")
    return parser.parse_known_args(argv)[0].app_settings

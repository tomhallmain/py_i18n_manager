"""The arguments of all commands."""

import argparse

from cli_commands import (
    apply, check, check_quality, compile_catalogs, export, list_entries, rules, serve, status, sync_base, write_files,
)
from utils.translations import _

COMMANDS = (
    status, check, check_quality, list_entries, rules, export, apply, write_files, compile_catalogs, sync_base,
)


def parse_args(argv):
    parser = argparse.ArgumentParser(
        prog="python cli.py", description=_("Work on the translations of a project without the app's window."),
        allow_abbrev=False,
    )
    subparsers = parser.add_subparsers(dest="command", metavar=_("command"), required=True)
    for command in COMMANDS:
        description = command.get_description()
        # Without abbreviations, since the runner looks for --app-settings before this parser exists.
        subparser = subparsers.add_parser(
            command.NAME, help=description, description=description, allow_abbrev=False
        )
        subparser.add_argument("project", help=_("Project directory"))
        subparser.add_argument("--default-locale", help=_("Locale of the original texts (default: en)"))
        subparser.add_argument(
            "--app-settings", action="store_true",
            help=_("Use a copy of the app's settings, with those of the project"),
        )
        subparser.add_argument(
            "--inside", action="append", metavar="PATH",
            help=_("Refuse a project with files outside of this folder; can be repeated"),
        )
        command.add_options(subparser)
        subparser.set_defaults(run=command.run)
    # For the list of commands; the runner starts the server without this parser.
    subparsers.add_parser(serve.NAME, help=serve.get_description())
    return parser.parse_args(argv)

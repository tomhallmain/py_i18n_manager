"""``mcp``: starts the MCP server.

Unlike the other commands it runs in the user's own environment, which the commands started by
the server need to find the app's settings. It therefore loads neither settings nor config.
"""

import argparse
import logging
import os
import sys

from cli_commands import EXIT_FAILED, EXIT_OK
from cli_commands.runner import SERVER_COMMAND
from utils.translations import _

NAME = SERVER_COMMAND


def get_description():
    return _("Serve these commands to an MCP client over standard input and output.")


def add_options(parser):
    parser.add_argument(
        "--root", dest="roots", action="append", required=True, metavar="PATH",
        help=_("Folder whose projects the client may use; can be repeated"),
    )
    parser.add_argument(
        "--app-settings", action="store_true",
        help=_("Use a copy of the app's settings, with those of the project"),
    )
    parser.add_argument(
        "--allow-write", action="store_true", help=_("Also offer the tools that change translation files"),
    )
    parser.add_argument(
        "--allow-sync", action="store_true",
        help=_("Also offer the tool that updates the base file, which can run code of the project"),
    )


def main(argv):
    """Run the server until its input ends; returns the exit code. *argv* has no command name."""
    description = get_description()
    parser = argparse.ArgumentParser(prog=f"python cli.py {NAME}", description=description, allow_abbrev=False)
    add_options(parser)
    args = parser.parse_args(argv)
    missing = [root for root in args.roots if not os.path.isdir(root)]
    if missing:
        print(_("Folders not found: {0}").format(", ".join(missing)), file=sys.stderr)
        return EXIT_FAILED
    try:
        # Version 1 of the package has no such module.
        import mcp.server.mcpserver  # noqa: F401
    except ImportError as e:
        print(_("The MCP server needs further packages: pip install -r {0} ({1})").format(
            "requirements-mcp.txt", e
        ), file=sys.stderr)
        return EXIT_FAILED
    from mcp_server.server import LOGGER_NAME, create_server

    # Standard output belongs to the protocol.
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger = logging.getLogger(LOGGER_NAME)
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        create_server(
            args.roots, app_settings=args.app_settings, allow_write=args.allow_write, allow_sync=args.allow_sync,
        ).run()
    except KeyboardInterrupt:
        pass
    return EXIT_OK

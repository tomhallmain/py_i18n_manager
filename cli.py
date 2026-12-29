"""Command line access to translation projects: ``python cli.py <command> <project>``.

``python cli.py --help`` lists the commands. Works from any directory.
"""

import sys

from cli_commands.runner import main

if __name__ == "__main__":
    sys.exit(main())

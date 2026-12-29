"""The commands of ``cli.py``.

Each command module has ``NAME``, ``get_description()``, ``add_options(parser)`` and
``run(args)``, which returns the output and the exit code.
"""

EXIT_OK = 0
EXIT_FINDINGS = 1
EXIT_FAILED = 2


class CommandError(Exception):
    """The command cannot be carried out; the message is for the user."""

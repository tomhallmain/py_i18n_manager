"""``export``: the translations as a correction list."""

import sys

from cli_commands import EXIT_OK
from cli_commands.project import add_locale_option, add_pot_option, load_project
from i18n.correction_list import catalog_rows, format_rows
from utils.translations import _

NAME = "export"


def get_description():
    return _("Export the translations of a project as a correction list (TSV).")


def add_options(parser):
    add_locale_option(parser, _("Export only this locale; can be repeated"))
    add_pot_option(parser)
    parser.add_argument("--output", metavar="FILE", help=_("File to write (default: standard output)"))


def run(args):
    project = load_project(args)
    project.require_locales(args.locale, allow_default=False)
    locales = list(dict.fromkeys(args.locale or project.translated_locales))
    rows = catalog_rows(project.manager.translations, locales, project.default_locale)
    content = format_rows(rows)
    if not args.output:
        return content, EXIT_OK
    # Encoded first, so that a text that cannot be encoded leaves an existing file as it is.
    data = content.encode("utf-8")
    with open(args.output, "wb") as f:
        f.write(data)
    print(_("Exported {0} translation(s) to {1}").format(len(rows), args.output), file=sys.stderr)
    return "", EXIT_OK

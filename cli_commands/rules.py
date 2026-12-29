"""``rules``: the project's rules file, once it is known to be valid."""

import os
import tomllib

from cli_commands import EXIT_OK
from cli_commands.project import add_format_option, as_json, open_project, require_valid_rules
from utils.translations import _

NAME = "rules"


def get_description():
    return _("Show the rules for the translations of a project, such as its glossary. Nothing is written.")


def add_options(parser):
    add_format_option(parser)


def run(args):
    project = open_project(args)
    path = os.path.abspath(project.manager.get_project_rules_path())
    exists = os.path.isfile(path)
    require_valid_rules(project, project.manager.load_project_rules().errors)
    content = ""
    if exists:
        with open(path, encoding="utf-8") as f:
            content = f.read()
    if args.format == "json":
        return as_json({"rules_file": path if exists else None, "rules": tomllib.loads(content)}), EXIT_OK
    return content if exists else _("The project has no rules file: {0}").format(path), EXIT_OK

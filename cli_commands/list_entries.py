"""``list``: the entries of a project with their translations."""

import argparse
from itertools import islice

from cli_commands import EXIT_OK
from cli_commands.project import add_format_option, add_locale_option, add_pot_option, as_json, load_project
from cli_commands.status import STATE_FUZZY, STATE_MISSING, STATE_TRANSLATED, get_state
from utils.translations import _

NAME = "list"

ALL_STATES = "all"


def get_description():
    return _("List the entries of a project with their translations. Nothing is written.")


def _count(text):
    try:
        number = int(text)
    except ValueError:
        number = -1
    if number < 0:
        raise argparse.ArgumentTypeError(_("not a whole number from 0: {0}").format(text))
    return number


def add_options(parser):
    add_locale_option(parser, _("List only this locale; can be repeated"))
    add_pot_option(parser)
    parser.add_argument(
        "--state", choices=(ALL_STATES, STATE_MISSING, STATE_FUZZY, STATE_TRANSLATED), default=ALL_STATES,
        help=_("List only translations in this state"),
    )
    parser.add_argument("--search", metavar="TEXT", help=_("List only entries that contain this text, in any case"))
    parser.add_argument("--limit", type=_count, help=_("List at most this many entries"))
    parser.add_argument("--offset", type=_count, default=0, help=_("Skip this many entries"))
    add_format_option(parser)


def _describe(group, locales, wanted_state, default_locale):
    """The entry with its translations in the wanted state."""
    translations = {}
    for locale in locales:
        state = get_state(group, locale)
        if wanted_state not in (ALL_STATES, state):
            continue
        translations[locale] = {"text": group.get_translation_as_text(locale), "state": state}
        suggestion = group.get_former_translation(locale)
        if suggestion:
            translations[locale]["former_translation"] = suggestion
    return {
        "msgctxt": group.key.context,
        "msgid": group.key.msgid,
        "source": group.get_source_text(default_locale)[0],
        "comment": group.usage_comment or "",
        "references": [":".join(str(part) for part in place if part) for place in group.occurrences],
        "translations": translations,
    }


def _contains(entry, text):
    text = text.casefold()
    texts = [entry["msgid"], entry["source"], *(t["text"] for t in entry["translations"].values())]
    return any(text in candidate.casefold() for candidate in texts)


def _as_text(entries, total):
    lines = []
    for entry in entries:
        context = f"{entry['msgctxt']!r}: " if entry["msgctxt"] else ""
        lines.append(f"{context}{entry['msgid']!r}")
        if entry["source"] != entry["msgid"]:
            lines.append(f"    {entry['source']!r}")
        for locale, translation in entry["translations"].items():
            lines.append(f"    {locale}: {translation['state']}: {translation['text']!r}")
    lines.append(_("{0} of {1} entries").format(len(entries), total))
    return "\n".join(lines)


def run(args):
    project = load_project(args)
    project.require_locales(args.locale, allow_default=False)
    locales = list(dict.fromkeys(args.locale or project.translated_locales))
    entries = [
        entry for entry in (
            _describe(group, locales, args.state, project.default_locale) for group in project.base_groups
        )
        # Without a filter for the state, entries of a project without translations count too.
        if (entry["translations"] or args.state == ALL_STATES)
        and (not args.search or _contains(entry, args.search))
    ]
    stop = None if args.limit is None else args.offset + args.limit
    shown = list(islice(entries, args.offset, stop))
    if args.format == "json":
        return as_json({"total": len(entries), "offset": args.offset, "entries": shown}), EXIT_OK
    return _as_text(shown, len(entries)), EXIT_OK

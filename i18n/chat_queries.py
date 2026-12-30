"""What the queries of the chat have in common: reading arguments and limiting results."""

import json
from typing import Any, List, Mapping, Sequence

from .project_comparison import Catalog, ProjectCatalogs
from .translation_group import TranslationGroup

# Longer texts are shortened for the model, except where it needs them in full.
MAX_TEXT_LENGTH = 300
# Of one query result.
MAX_RESULT_CHARS = 12000


class QueryError(Exception):
    """A query that cannot be run; the text is for the model."""


def shorten(text: str) -> str:
    return text if len(text) <= MAX_TEXT_LENGTH else text[:MAX_TEXT_LENGTH] + "…"


def get_string(query: Mapping[str, Any], name: str) -> str:
    value = query.get(name)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise QueryError(f'"{name}" must be a string.')
    return value


def get_strings(query: Mapping[str, Any], name: str) -> List[str]:
    value = query.get(name)
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise QueryError(f'"{name}" must be a list of strings.')
    return [item for item in value if item.strip()]


def get_skip(query: Mapping[str, Any]) -> int:
    value = query.get("skip")
    if value is None:
        return 0
    if not isinstance(value, int) or value < 0:
        raise QueryError('"skip" must be a number.')
    return value


def limited(items: Sequence[dict], max_count: int) -> List[dict]:
    """The first items, as many as fit into a query result."""
    kept, size = [], 0
    for item in items[:max_count]:
        size += len(json.dumps(item, ensure_ascii=False))
        if kept and size > MAX_RESULT_CHARS:
            break
        kept.append(item)
    return kept


def project_name(catalogs: ProjectCatalogs, name: str) -> str:
    names = list(catalogs.projects)
    if name in names:
        return name
    similar = [known for known in names if known.casefold() == name.strip().casefold()]
    if len(similar) != 1:
        raise QueryError(f"Unknown project: {name}. Projects: {', '.join(names)}")
    return similar[0]


def known_locales(catalog: Catalog, locales: Sequence[str]) -> List[str]:
    """The locales as the catalog spells them, without its default locale."""
    known = {locale.casefold().replace("-", "_"): locale for locale in catalog.translated_locales}
    found = []
    for locale in locales:
        if (key := locale.strip().casefold().replace("-", "_")) not in known:
            raise QueryError(f"Unknown language: {locale}. Languages: {', '.join(known.values())}")
        found.append(known[key])
    return found


def find_groups(catalog: Catalog, msgid: str, context: Any = None) -> List[TranslationGroup]:
    groups = [group for group in catalog.groups if group.key.msgid == msgid] or catalog.find([msgid])
    if not groups:
        wanted = " ".join(msgid.split()).casefold()
        groups = [
            group for group in catalog.groups
            if any(" ".join(text.split()).casefold() == wanted
                   for text in (group.key.msgid, *catalog.match_texts(group)))
        ]
    if isinstance(context, str) and context.strip():
        groups = [group for group in groups if group.key.context == context.strip()]
    if not groups:
        raise QueryError('No such message in this project. Find its msgid with "search".')
    return groups

"""Correction lists: a catalog as TSV, with a column for proposed translations.

One row per locale and message, in UTF-8 with ``\n`` as line end. The first row has the column
names, which are never translated.
"""

import re
from typing import Any, Dict, Iterable, List, Mapping, Sequence

from .translation_group import TranslationGroup

COLUMNS = ("locale", "msgctxt", "msgid", "current", "proposed", "severity", "note")
# Only in catalogs whose keys are not the source text; for the reader of the list.
SOURCE_COLUMN = "source"

_ESCAPES = {"\\": "\\\\", "\t": "\\t", "\n": "\\n", "\r": "\\r"}
_UNESCAPES = {escaped: char for char, escaped in _ESCAPES.items()}


def escape_field(text: str) -> str:
    return re.sub(r"[\\\t\n\r]", lambda match: _ESCAPES[match.group()], text)


def unescape_field(field: str) -> str:
    """The text of a field. Raises ValueError with the sequence if it is not a known escape."""
    def unescape(match):
        if match.group() not in _UNESCAPES:
            raise ValueError(match.group())
        return _UNESCAPES[match.group()]

    return re.sub(r"\\.?", unescape, field, flags=re.DOTALL)


def catalog_rows(
    translations: Mapping[Any, TranslationGroup], locales: Sequence[str], default_locale: str
) -> List[Dict[str, str]]:
    """A row without proposal for each message and locale, missing translations included.

    ``current`` is the text exactly as stored. Stale messages are left out, since writing the
    catalog removes them.
    """
    rows = []
    for group in translations.values():
        if not group.is_in_base:
            continue
        source, _locale = group.get_source_text(default_locale)
        rows.extend({
            "locale": locale,
            "msgctxt": group.key.context,
            "msgid": group.key.msgid,
            SOURCE_COLUMN: source,
            "current": group.get_translation_as_text(locale),
        } for locale in locales)
    return rows


def format_rows(rows: Iterable[Mapping[str, str]]) -> str:
    """The content of a correction list. Columns that a row does not have are empty."""
    rows = list(rows)
    columns = list(COLUMNS)
    if any(row.get(SOURCE_COLUMN) and row[SOURCE_COLUMN] != row["msgid"] for row in rows):
        columns.insert(columns.index("current"), SOURCE_COLUMN)
    lines = ["\t".join(columns)]
    lines.extend("\t".join(escape_field(row.get(column, "")) for column in columns) for row in rows)
    return "\n".join(lines) + "\n"

"""Correction lists: a catalog as TSV, with a column for proposed translations.

One row per locale and message, in UTF-8 with ``\n`` as line end. The first row has the column
names, which are never translated.
"""

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .translation_checks import AnswerChecker
from .translation_group import TranslationGroup, TranslationKey
from utils.translations import _

COLUMNS = ("locale", "msgctxt", "msgid", "current", "proposed", "severity", "note")
# Only in catalogs whose keys are not the source text; for the reader of the list.
SOURCE_COLUMN = "source"
_REQUIRED_COLUMNS = COLUMNS[:5]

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


class CorrectionListError(Exception):
    """The file as a whole cannot be read as a correction list."""


def read_rows(content: bytes) -> Tuple[List[Dict[str, str]], List[Tuple[int, str]]]:
    """The rows of a correction list, and line number and reason for each line that is not valid.

    Columns are found by name; unknown ones are ignored.
    """
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise CorrectionListError(_("The file is not UTF-8: {0}").format(e)) from e
    # Not splitlines(), which also splits at characters that a text can contain, such as U+2028.
    header, *lines = [line.removesuffix("\r") for line in text.removesuffix("\n").split("\n")]
    names = header.split("\t")
    missing = [name for name in _REQUIRED_COLUMNS if name not in names]
    if missing:
        raise CorrectionListError(_("Line 1: missing columns: {0}").format(", ".join(missing)))
    repeated = sorted({name for name in names if name in COLUMNS and names.count(name) > 1})
    if repeated:
        raise CorrectionListError(_("Line 1: repeated columns: {0}").format(", ".join(repeated)))

    rows, errors = [], []
    for number, line in enumerate(lines, 2):
        fields = line.split("\t")
        if len(fields) != len(names):
            errors.append((number, _("{0} fields, expected {1}").format(len(fields), len(names))))
            continue
        try:
            rows.append({name: unescape_field(value) for name, value in zip(names, fields) if name in COLUMNS})
        except ValueError as e:
            errors.append((number, _("Unknown escape sequence: {0}").format(e)))
    return rows, errors


class CorrectionStatus(Enum):
    APPLICABLE = "applicable"
    CHECK_FAILED = "check_failed"
    DIFFERS = "differs"
    CONFLICTING = "conflicting"
    LIST_VALUE = "list_value"
    PLURAL_FORMS = "plural_forms"
    UNKNOWN_MESSAGE = "unknown_message"
    UNKNOWN_LOCALE = "unknown_locale"
    DONE = "done"
    NO_PROPOSAL = "no_proposal"

    def get_translated_value(self) -> str:
        return {
            CorrectionStatus.APPLICABLE: _("Applicable"),
            CorrectionStatus.CHECK_FAILED: _("Check failed"),
            CorrectionStatus.DIFFERS: _("Current text differs"),
            CorrectionStatus.CONFLICTING: _("Conflicting proposals"),
            CorrectionStatus.LIST_VALUE: _("List of values, not supported"),
            CorrectionStatus.PLURAL_FORMS: _("Plural forms, not supported"),
            CorrectionStatus.UNKNOWN_MESSAGE: _("Unknown message"),
            CorrectionStatus.UNKNOWN_LOCALE: _("Unknown locale"),
            CorrectionStatus.DONE: _("Already done"),
            CorrectionStatus.NO_PROPOSAL: _("No proposal"),
        }[self]


@dataclass
class Correction:
    """A row of a correction list compared with the catalog."""

    row: Dict[str, str]
    status: CorrectionStatus
    key: TranslationKey
    source: str = ""
    # The text in the catalog; None if it has no such message or locale.
    catalog_text: Optional[str] = None
    problems: List[str] = field(default_factory=list)

    @property
    def is_selectable(self) -> bool:
        return self.status in (CorrectionStatus.APPLICABLE, CorrectionStatus.CHECK_FAILED)

    def reason(self) -> str:
        """The status with its details."""
        details = list(self.problems)
        if self.status == CorrectionStatus.DIFFERS:
            details.append(self.catalog_text)
        return ": ".join([self.status.get_translated_value(), *([", ".join(details)] if details else [])])


def compare_rows(
    rows: Sequence[Dict[str, str]],
    translations: Mapping[Any, TranslationGroup],
    locales: Sequence[str],
    checker: AnswerChecker,
) -> List[Correction]:
    """What can be done with each row, in the order of ``rows``. Changes nothing."""
    proposals: Dict[Tuple[str, TranslationKey], set] = {}
    keys = [TranslationKey(row["msgid"], context=row["msgctxt"]) for row in rows]
    for row, key in zip(rows, keys):
        if row["proposed"].strip():
            proposals.setdefault((row["locale"], key), set()).add(row["proposed"])

    corrections = []
    for row, key in zip(rows, keys):
        locale, proposed = row["locale"], row["proposed"]
        correction = Correction(row, CorrectionStatus.APPLICABLE, key)
        corrections.append(correction)
        group = translations.get(key)
        if locale not in locales:
            correction.status = CorrectionStatus.UNKNOWN_LOCALE
            continue
        # Stale messages count as unknown, since writing the catalog removes them.
        if group is None or not group.is_in_base:
            correction.status = CorrectionStatus.UNKNOWN_MESSAGE
            continue
        correction.source, source_locale = group.get_source_text(checker.default_locale)
        correction.catalog_text = group.get_translation_as_text(locale)
        if not proposed.strip():
            correction.status = CorrectionStatus.NO_PROPOSAL
        elif len(proposals[locale, key]) > 1:
            correction.status = CorrectionStatus.CONFLICTING
        elif correction.catalog_text == proposed:
            correction.status = CorrectionStatus.DONE
        elif isinstance(group.get_translation(locale), list):
            correction.status = CorrectionStatus.LIST_VALUE
        elif group.has_plural:
            correction.status = CorrectionStatus.PLURAL_FORMS
        elif correction.catalog_text != row["current"]:
            correction.status = CorrectionStatus.DIFFERS
        else:
            if correction.source:
                correction.problems = [
                    error.description
                    for error in checker.find_errors(correction.source, locale, proposed, source_locale)
                ]
            if _is_quoted(proposed) and not _is_quoted(row["current"]) and not _is_quoted(correction.source):
                correction.problems.append(_("Quotes around the text, possibly added by a spreadsheet"))
            if correction.problems:
                correction.status = CorrectionStatus.CHECK_FAILED
    return corrections


def _is_quoted(text: str) -> bool:
    return len(text) > 1 and text.startswith('"') and text.endswith('"')


def rows_not_applied(corrections: Iterable[Correction], applied: Iterable[Correction]) -> List[Dict[str, str]]:
    """The rows that still need attention, with the reason before their ``note``.

    Rows without proposal and those already done are left out.
    """
    applied_ids = {id(correction) for correction in applied}
    rows = []
    for correction in corrections:
        if id(correction) in applied_ids or correction.status in (
            CorrectionStatus.DONE, CorrectionStatus.NO_PROPOSAL
        ):
            continue
        reason = _("Not selected") if correction.status == CorrectionStatus.APPLICABLE else correction.reason()
        note = correction.row.get("note", "")
        rows.append({**correction.row, "note": f"{reason} | {note}" if note else reason})
    return rows

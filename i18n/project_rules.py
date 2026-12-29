"""A project's translation rules: ``i18n-rules.toml`` in its locale folder.

The file is versioned with the project, so its rules are the same on every machine.
"""

import os
import re
import tomllib
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Pattern, Tuple

from .protected_text import remove_protected_text
from utils.translations import _

RULES_FILE_NAME = "i18n-rules.toml"

WIDTH_FULL = "full"
WIDTH_HALF = "half"

_LOCALE_CODE = re.compile(r"[a-z]{2,3}(?:[_-][A-Za-z0-9]{2,8})*")


@dataclass(frozen=True)
class Term:
    """A glossary entry; the mappings are per locale, to be read with :func:`for_locale`."""

    source: str
    note: str = ""
    translations: Mapping[str, str] = field(default_factory=dict)
    avoid: Mapping[str, Tuple[str, ...]] = field(default_factory=dict)

    def spans_in(self, original: str) -> List[Tuple[int, int]]:
        """Where *original* has the term as a word, in any case or as an English plural."""
        forms = (self.source, self.source + "s", self.source + "es")
        return [
            match.span() for form in forms for match in whole_text_pattern(form, re.IGNORECASE).finditer(original)
        ]


@dataclass(frozen=True)
class Style:
    address: str = ""
    space_before_punctuation: str = ""
    punctuation_width: str = ""


@dataclass(frozen=True)
class CustomRule:
    """Where ``source`` matches the original, the translation has to match ``require`` and not ``forbid``."""

    name: str
    source: Pattern[str]
    require: Optional[Pattern[str]] = None
    forbid: Optional[Pattern[str]] = None
    locales: Tuple[str, ...] = ()


@dataclass(frozen=True)
class ProjectRules:
    protected_patterns: Tuple[Pattern[str], ...] = ()
    terms: Tuple[Term, ...] = ()
    styles: Mapping[str, Style] = field(default_factory=dict)
    custom_rules: Tuple[CustomRule, ...] = ()
    # What is wrong with the file, each with its place. The rules hold the valid parts.
    errors: Tuple[str, ...] = ()

    def terms_in(self, original: str) -> List[Term]:
        """The glossary terms of *original*.

        Protected texts do not count, nor does a term that is only there as part of a longer one.
        """
        text = remove_protected_text(original, original, self.protected_patterns)
        found = [(term, term.spans_in(text)) for term in self.terms]
        spans = [span for _term, term_spans in found for span in term_spans]
        return [
            term for term, term_spans in found
            if any(
                not any(start <= span[0] and span[1] <= end and (start, end) != span for start, end in spans)
                for span in term_spans
            )
        ]


def for_locale(values: Mapping[str, Any], locale: str) -> Any:
    """The entry for *locale*, else for its language: ``de`` applies to ``de_AT`` too. None without one."""
    by_name = {_normalize_locale(name): value for name, value in values.items()}
    name = _normalize_locale(locale)
    while name and name not in by_name:
        name = name.rpartition("_")[0]
    return by_name.get(name)


def whole_text_pattern(text: str, flags: int = 0) -> Pattern[str]:
    """Matches *text* where it is not part of a longer ASCII word."""
    before = r"(?<![A-Za-z0-9_])" if re.match(r"[A-Za-z0-9_]", text) else ""
    after = r"(?![A-Za-z0-9_])" if re.search(r"[A-Za-z0-9_]\Z", text) else ""
    return re.compile(before + re.escape(text) + after, flags)


def load_project_rules(path: str) -> ProjectRules:
    """Read the rules file at *path*; without a file there are no rules."""
    if not os.path.isfile(path):
        return ProjectRules()
    try:
        with open(path, "rb") as f:
            data = tomllib.load(f)
    except (OSError, ValueError) as e:
        return ProjectRules(errors=(str(e),))
    return _Reader().read(data)


def _normalize_locale(locale: str) -> str:
    return locale.replace("-", "_").lower()


class _Reader:
    """Turns the parsed file into rules and collects the errors.

    Places are named like ``terms[2].de``; the first entry is 1.
    """

    def __init__(self):
        self.errors: List[str] = []

    def read(self, data: Dict[str, Any]) -> ProjectRules:
        self._report_unknown(data, "", ("protected", "protected_patterns", "style", "terms", "rules"))
        protected = [whole_text_pattern(text) for _place, text in self._texts(data, "protected", "")]
        for place, text in self._texts(data, "protected_patterns", ""):
            protected.append(self._compile(text, place))
        terms = [self._term(table, place) for place, table in self._tables(data, "terms")]
        custom_rules = [self._custom_rule(table, place) for place, table in self._tables(data, "rules")]
        return ProjectRules(
            protected_patterns=tuple(filter(None, protected)),
            terms=tuple(filter(None, terms)),
            styles=self._styles(data),
            custom_rules=tuple(filter(None, custom_rules)),
            errors=tuple(self.errors),
        )

    def _styles(self, data) -> Dict[str, Style]:
        styles = {}
        for locale, table in self._table(data, "style", "").items():
            place = f"style.{locale}"
            if not _LOCALE_CODE.fullmatch(locale):
                self.errors.append(_("{0}: unknown locale").format(place))
            elif not isinstance(table, dict):
                self.errors.append(_("{0}: table expected").format(place))
            else:
                self._report_unknown(table, place, ("address", "space_before_punctuation", "punctuation_width"))
                width = self._text(table, "punctuation_width", place)
                if width not in ("", WIDTH_FULL, WIDTH_HALF):
                    self.errors.append(_("{0}: \"full\" or \"half\" expected").format(f"{place}.punctuation_width"))
                    width = ""
                styles[locale] = Style(
                    address=self._text(table, "address", place),
                    space_before_punctuation=self._text(table, "space_before_punctuation", place),
                    punctuation_width=width,
                )
        return styles

    def _term(self, table, place) -> Optional[Term]:
        locales = [key for key in table if key not in ("source", "note", "avoid") and _LOCALE_CODE.fullmatch(key)]
        self._report_unknown(table, place, ("source", "note", "avoid", *locales))
        avoid_table = self._table(table, "avoid", place)
        self._report_unknown(avoid_table, f"{place}.avoid", filter(_LOCALE_CODE.fullmatch, avoid_table))
        source = self._text(table, "source", place, required=True)
        translations = {locale: self._text(table, locale, place) for locale in locales}
        avoid = {
            locale: tuple(text for _place, text in self._texts(avoid_table, locale, f"{place}.avoid"))
            for locale in avoid_table if _LOCALE_CODE.fullmatch(locale)
        }
        if not source:
            return None
        return Term(
            source=source,
            note=self._text(table, "note", place),
            translations={locale: text for locale, text in translations.items() if text},
            avoid=avoid,
        )

    def _custom_rule(self, table, place) -> Optional[CustomRule]:
        self._report_unknown(table, place, ("name", "source", "require", "forbid", "locales"))
        errors_before = len(self.errors)
        name = self._text(table, "name", place, required=True)
        source = self._text(table, "source", place, required=True)
        # One of the two is needed; `require` is the one named when both are missing.
        require = self._text(table, "require", place, required="forbid" not in table)
        forbid = self._text(table, "forbid", place)
        locales = tuple(text for _place, text in self._texts(table, "locales", place))
        patterns = {
            key: self._compile(text, f"{place}.{key}") if text else None
            for key, text in (("source", source), ("require", require), ("forbid", forbid))
        }
        if len(self.errors) > errors_before:
            return None
        return CustomRule(name=name, locales=locales, **patterns)

    def _report_unknown(self, table, place, known) -> None:
        for key in table.keys() - set(known):
            self.errors.append(_("{0}: unknown key").format(self._join(place, key)))

    def _text(self, table, key, place, required=False) -> str:
        value = table.get(key)
        if value is None and not required:
            return ""
        if not isinstance(value, str) or not value:
            self.errors.append(_("{0}: text expected").format(self._join(place, key)))
            return ""
        return value

    def _texts(self, table, key, place) -> List[Tuple[str, str]]:
        """The non-empty texts of a list, each with its place."""
        values = table.get(key, [])
        place = self._join(place, key)
        if not isinstance(values, list):
            self.errors.append(_("{0}: list expected").format(place))
            return []
        texts = []
        for number, value in enumerate(values, start=1):
            if isinstance(value, str) and value:
                texts.append((f"{place}[{number}]", value))
            else:
                self.errors.append(_("{0}: text expected").format(f"{place}[{number}]"))
        return texts

    def _table(self, table, key, place) -> Dict[str, Any]:
        value = table.get(key, {})
        if isinstance(value, dict):
            return value
        self.errors.append(_("{0}: table expected").format(self._join(place, key)))
        return {}

    def _tables(self, data, key) -> List[Tuple[str, Dict[str, Any]]]:
        values = data.get(key, [])
        if not isinstance(values, list):
            self.errors.append(_("{0}: list expected").format(key))
            return []
        tables = []
        for number, value in enumerate(values, start=1):
            if isinstance(value, dict):
                tables.append((f"{key}[{number}]", value))
            else:
                self.errors.append(_("{0}: table expected").format(f"{key}[{number}]"))
        return tables

    def _compile(self, pattern, place) -> Optional[Pattern[str]]:
        try:
            return re.compile(pattern)
        except re.error as e:
            self.errors.append(_("{0}: invalid pattern: {1}").format(place, e))
            return None

    @staticmethod
    def _join(place, key) -> str:
        return f"{place}.{key}" if place else key

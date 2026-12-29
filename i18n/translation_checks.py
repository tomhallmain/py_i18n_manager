"""The checks of a translation group as one list of findings."""

from dataclasses import dataclass
from typing import List

from .character_checks import adds_non_breaking_hyphen, breaks_punctuation_style
from .project_rules import for_locale
from .translation_group import TranslationGroup
from utils.translations import _

SEVERITY_ERROR = "error"
SEVERITY_HINT = "hint"


@dataclass(frozen=True)
class Finding:
    """One problem in one locale. ``check_id`` is stable and untranslated."""
    check_id: str
    severity: str
    locale: str
    description: str


def other_error_name(check_id: str) -> str:
    """Name of an error from :meth:`TranslationGroup.get_other_errors`."""
    return {
        "protected_text": _("Protected text changed"),
        "escaped_quotes": _("Escaped quotes"),
        "foreign_letters": _("Letters from another script"),
    }[check_id]


def find_problems(
    group: TranslationGroup,
    locales: List[str],
    ignore_patterns: tuple[str, ...] = tuple(),
) -> List[Finding]:
    """What :meth:`TranslationGroup.get_invalid_translations` finds, then the hints about characters.

    A missing translation is reported as missing only.
    """
    invalid = group.get_invalid_translations(locales, ignore_patterns=ignore_patterns)
    results = (
        ("missing", _("Missing"), invalid.missing_locales),
        ("unicode", _("Invalid Unicode"), invalid.invalid_unicode_locales),
        ("placeholders", _("Invalid Indices"), invalid.invalid_index_locales),
        *(
            (check_id, other_error_name(check_id), [loc for loc, ids in invalid.other_errors.items() if check_id in ids])
            for check_id in ("protected_text", "escaped_quotes", "foreign_letters")
        ),
        ("braces", _("Invalid Braces"), invalid.invalid_brace_locales),
        ("outer_spaces", _("Invalid Leading Space"), invalid.invalid_leading_space_locales),
        ("newlines", _("Invalid Newline"), invalid.invalid_newline_locales),
        ("character_set", _("Invalid Character Set"), invalid.invalid_character_set_locales),
    )
    return [
        Finding(check_id, SEVERITY_ERROR, locale, description)
        for check_id, description, found_locales in results
        for locale in sorted(found_locales)
        if check_id == "missing" or locale not in invalid.missing_locales
    ] + _find_hints(group, locales, invalid.other_errors)


def _find_hints(group, locales, other_errors) -> List[Finding]:
    original = group.get_translation_as_text(group.default_locale) or group.key.msgid
    hints = []
    for locale in locales:
        text = group.get_translation_as_text(locale)
        if locale == group.default_locale or not text.strip():
            continue
        # In protected text, the hyphen is already reported as an error.
        if adds_non_breaking_hyphen(original, text) and "protected_text" not in other_errors.get(locale, ()):
            hints.append(Finding("non_breaking_hyphen", SEVERITY_HINT, locale, _("Non-breaking hyphen")))
        style = for_locale(group.project_rules.styles, locale)
        if style and breaks_punctuation_style(text, style):
            hints.append(Finding("punctuation_style", SEVERITY_HINT, locale, _("Punctuation style")))
    return hints

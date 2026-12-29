"""The checks of a translation group as one list of findings."""

from dataclasses import dataclass
from typing import List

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


def find_problems(
    group: TranslationGroup,
    locales: List[str],
    ignore_patterns: tuple[str, ...] = tuple(),
) -> List[Finding]:
    """List what :meth:`TranslationGroup.get_invalid_translations` finds.

    A missing translation is reported as missing only.
    """
    invalid = group.get_invalid_translations(locales, ignore_patterns=ignore_patterns)
    results = (
        ("missing", _("Missing"), invalid.missing_locales),
        ("unicode", _("Invalid Unicode"), invalid.invalid_unicode_locales),
        ("placeholders", _("Invalid Indices"), invalid.invalid_index_locales),
        ("protected_text", _("Protected text changed"), invalid.other_error_locales),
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
    ]

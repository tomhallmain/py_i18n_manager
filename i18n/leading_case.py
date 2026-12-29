"""Whether a translation starts in the same case, upper or lower, as the original."""

import re
import unicodedata
from typing import Pattern, Sequence

from .protected_text import remove_protected_text
from .valid_exclusions_by_language import base_language

# There, a capital at the start can also be that of a noun.
_LANGUAGES_WITH_CAPITALIZED_NOUNS = frozenset({"de", "gsw", "lb", "nds"})

# Capitalized in English anywhere in a sentence, and in many other languages nowhere.
_ENGLISH_DAYS_AND_MONTHS = frozenset(
    "monday tuesday wednesday thursday friday saturday sunday mon tue tues wed thu thur thurs fri sat sun "
    "january february march april may june july august september october november december "
    "jan feb mar apr jun jul aug sep sept oct nov dec".split()
)

_ENTITY = re.compile(r"&#?\w+;")
_MARKUP_TAG = re.compile(r"</?[A-Za-z][^>]*>")
_FIRST_WORD = re.compile(r"([\W_]*)([^\W_]+)")
_WORD = re.compile(r"[^\W_]+")
# Afrikaans "'n", Dutch "'t" and "'s": the word after it takes the capital.
_SHORTENED_ARTICLE = re.compile(r"['’]\w{1,2}\s")
_PLACEHOLDER = "{}"


def _first_word(text: str) -> str:
    """The word whose first letter shows the case of the start; empty if there is none.

    Placeholders, numbers, acronyms and names such as iPhone show nothing, and neither do texts
    with letters of a script without case, or with small letters only (Georgian).
    """
    text = _MARKUP_TAG.sub("", _ENTITY.sub(" ", text)).strip()
    if any(unicodedata.category(ch) == "Lo" and not ch.islower() for ch in text):
        return ""
    match = _FIRST_WORD.match(text)
    if not match or _SHORTENED_ARTICLE.match(text) or re.search("[{%$]", match[1]):
        return ""
    word = match[2]
    first = word[0]
    has_case = first.isupper() or (first.islower() and first.title() != first)
    return word if has_case and word[1:] == word[1:].lower() else ""


def has_leading_case_mismatch(
    original: str, translation: str, original_locale: str, locale: str,
    protected_patterns: Sequence[Pattern[str]] = (),
) -> bool:
    """Whether one text starts with a capital and the other with a small letter, for no known reason."""
    first = _first_word(remove_protected_text(original, original, protected_patterns, _PLACEHOLDER))
    other = _first_word(remove_protected_text(original, translation, protected_patterns, _PLACEHOLDER))
    if not first or not other or first[0].isupper() == other[0].isupper():
        return False
    capitalized_in = original_locale if first[0].isupper() else locale
    if base_language(capitalized_in) in _LANGUAGES_WITH_CAPITALIZED_NOUNS:
        return False
    if base_language(original_locale) == "en" and first.lower() in _ENGLISH_DAYS_AND_MONTHS:
        return False
    # A word that moved keeps its case: "Python files", "fichiers Python".
    return first not in _WORD.findall(translation) and other not in _WORD.findall(original)

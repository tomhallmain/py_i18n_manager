"""Existing translations of similar texts, as examples in LLM translation prompts.

Similar means sharing words, with rare words counting more than common ones: an example keeps a
term consistent only if it contains that term. A measure of closeness in meaning can be added:
it then chooses among the texts with a term, and adds texts that say the same in other words.
"""

import copy
import json
import math
import re
from collections import defaultdict
from itertools import islice
from typing import Any, Callable, Dict, FrozenSet, Iterator, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

from .translation_group import TranslationGroup

MAX_EXAMPLES = 5
# With several target locales in one request, as each example then has several translations.
MAX_EXAMPLES_MULTI_LOCALE = 3
# How many examples are chosen for overall similarity before those that add missing words.
MOST_SIMILAR_FIRST = 2
# Source text plus its longest translation.
MAX_EXAMPLE_LENGTH = 300

EXAMPLES_LABEL = (
    "Existing translations of similar texts. Use the same terms where the meaning is the same; "
    "they are examples, not rules:"
)

_PLACEHOLDERS = re.compile(r"%?\{[^{}]*\}|%\([^()]*\)[a-z]|%[a-z]\b|<[^<>]*>")
_WORDS = re.compile(r"[^\W\d_]{2,}")
_ENGLISH_STOP_WORDS = frozenset(
    "a all already also an and any are as at be been but by can could did do does for from had has "
    "have he her his how if in into is it its may more no not of off on one only or other our out "
    "per she should so some than that the their them then there these they this those to too up "
    "was we were what when where which while who will with would you your".split()
)


def _stem(word: str) -> str:
    """Common stem for the inflected forms of an English word; other words pass consistently."""
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith("s") and not word.endswith("ss") and len(word) > 3:
        word = word[:-1]
    for suffix in ("ing", "ed"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            word = word[:-len(suffix)]
            if len(word) > 3 and word[-1] == word[-2] and word[-1] not in "sl":
                word = word[:-1]
            break
    return word[:-1] if word.endswith("e") and len(word) > 3 else word


def word_forms(text: str) -> Dict[str, str]:
    """Stem -> first form of the words in ``text`` that say something about its subject."""
    forms: Dict[str, str] = {}
    for word in _WORDS.findall(_PLACEHOLDERS.sub(" ", text).casefold()):
        if word not in _ENGLISH_STOP_WORDS:
            forms.setdefault(_stem(word), word)
    return forms


def significant_words(text: str) -> FrozenSet[str]:
    """Stems of the words in ``text`` that say something about its subject."""
    return frozenset(word_forms(text))


class _Entry(NamedTuple):
    key: Any
    source_text: str
    words: FrozenSet[str]
    group: TranslationGroup


class TranslationExamples:
    """Finds examples in a copy of the catalog taken on creation.

    The copy lets a worker thread search while the GUI thread changes the catalog. An instance
    must be used by one thread at a time.
    """

    def __init__(
        self,
        translations: Mapping[Any, TranslationGroup],
        default_locale: str,
        ignore_patterns: Tuple[str, ...] = (),
        closeness: Optional[Callable[[str, Sequence[str]], Sequence[float]]] = None,
    ):
        """``closeness`` returns how close in meaning a text is to each of the others."""
        self._ignore_patterns = ignore_patterns
        self._closeness = closeness
        self._entries: List[_Entry] = []
        self._entries_with_word: Dict[str, List[int]] = defaultdict(list)
        self._invalid_locales: Dict[int, Set[str]] = {}
        for key, group in translations.items():
            if not group.is_in_base:
                continue
            source_text, source_locale = group.get_source_text(default_locale)
            words = significant_words(source_text)
            if not words:
                continue
            group = copy.copy(group)
            group.values = dict(group.values)
            # The checks compare each translation with this locale's text.
            group.default_locale = source_locale
            for word in words:
                self._entries_with_word[word].append(len(self._entries))
            self._entries.append(_Entry(key, source_text, words, group))

    def text_for(self, key: Any, source_text: str, locales: Sequence[str]) -> str:
        """Labelled examples for translating ``source_text``; empty if nothing is similar."""
        lines = self._select(key, source_text, locales)
        return "\n".join([EXAMPLES_LABEL, *lines]) if lines else ""

    def count_with_word(self, stem: str) -> int:
        """Number of entries whose source text has the word, translated or not."""
        return len(self._entries_with_word.get(stem, ()))

    def pairs_with_word(self, stem: str, locale: str, limit: Optional[int] = None) -> List[Tuple[str, str]]:
        """Source texts with the word and their usable translations, shortest first."""
        return list(islice(self._pairs(self._entries_with_word.get(stem, ()), locale), limit))

    def pairs(
        self, locale: str, limit: Optional[int] = None, accepts: Callable[[str], Any] = bool
    ) -> List[Tuple[str, str]]:
        """Source texts that ``accepts`` is true for and their usable translations, shortest first."""
        indexes = [i for i, entry in enumerate(self._entries) if accepts(entry.source_text)]
        return list(islice(self._pairs(indexes, locale), limit))

    def has_translations(self, locale: str, count: int) -> bool:
        """Whether there are at least ``count`` usable translations into ``locale``."""
        usable = (i for i in range(len(self._entries)) if self._usable_translation(i, locale))
        return sum(1 for _index in islice(usable, count)) == count

    def _pairs(self, indexes: Sequence[int], locale: str) -> Iterator[Tuple[str, str]]:
        for index in sorted(indexes, key=lambda i: (len(self._entries[i].source_text), i)):
            source_text = self._entries[index].source_text
            text = self._usable_translation(index, locale)
            if text and len(source_text) + len(text) <= MAX_EXAMPLE_LENGTH:
                yield source_text, text

    def _select(self, key: Any, source_text: str, locales: Sequence[str]) -> List[str]:
        """The most similar entries, then entries with words still missing, then similar ones.

        With a measure of closeness, one of the first entries is the closest in meaning, the
        closest are preferred among those sharing the same words, and they fill the rest.
        """
        limit = MAX_EXAMPLES if len(locales) == 1 else MAX_EXAMPLES_MULTI_LOCALE
        words = significant_words(source_text)
        closeness: Sequence[float] = ()
        if self._closeness and self._entries:
            closeness = self._closeness(source_text, [entry.source_text for entry in self._entries])
        ranking = self._ranking(words, closeness)
        by_meaning = sorted(range(len(closeness)), key=lambda i: (-closeness[i], i))
        missing = set(words)
        chosen: Dict[str, None] = {}

        def choose(candidates: Iterator[int], count: int) -> bool:
            added = 0
            for index in candidates:
                if added == count or len(chosen) == limit:
                    break
                entry = self._entries[index]
                line = None if entry.key == key else self._format(index, locales)
                if line and line not in chosen:
                    chosen[line] = None
                    missing.difference_update(entry.words)
                    added += 1
            return added > 0

        if by_meaning:
            choose(iter(ranking), MOST_SIMILAR_FIRST - 1)
            choose(iter(by_meaning), 1)
        else:
            choose(iter(ranking), MOST_SIMILAR_FIRST)
        while missing and len(chosen) < limit and choose(iter(self._ranking(missing, closeness)), 1):
            pass
        choose(iter(by_meaning or ranking), limit)
        return list(chosen)

    def _ranking(self, words: Set[str] | FrozenSet[str], closeness: Sequence[float] = ()) -> List[int]:
        """Entries sharing any of ``words``, best first; among equals the closest, then the shortest."""
        scores: Dict[int, float] = defaultdict(float)
        for word in sorted(words):
            indexes = self._entries_with_word.get(word, ())
            for index in indexes:
                scores[index] += math.log(1 + len(self._entries) / len(indexes))
        return sorted(scores, key=lambda i: (
            -round(scores[i], 6), -closeness[i] if closeness else 0, len(self._entries[i].source_text), i
        ))

    def _format(self, index: int, locales: Sequence[str]) -> Optional[str]:
        """One line with the usable translations of an entry; None if there are none."""
        entry = self._entries[index]
        translations = {}
        for locale in locales:
            text = self._usable_translation(index, locale)
            if text:
                translations[locale] = text
        if not translations:
            return None
        if len(entry.source_text) + max(map(len, translations.values())) > MAX_EXAMPLE_LENGTH:
            return None
        context = entry.group.message_context
        source = _quote(entry.source_text) + (f" (message context: {context})" if context else "")
        return f"- {source} -> " + ", ".join(f"{loc}: {_quote(text)}" for loc, text in translations.items())

    def _usable_translation(self, index: int, locale: str) -> str:
        """Translation without mechanical errors; empty if there is none.

        A text of several words that equals its source counts as untranslated.
        """
        entry = self._entries[index]
        text = entry.group.value_as_text(entry.group.values.get(locale) or "")
        if not text.strip() or (text == entry.source_text and len(text.split()) > 1):
            return ""
        if index not in self._invalid_locales:
            result = entry.group.get_invalid_translations((), ignore_patterns=self._ignore_patterns)
            self._invalid_locales[index] = set(result.get_invalid_locales())
        return "" if locale in self._invalid_locales[index] else text


def _quote(text: str) -> str:
    return json.dumps(text, ensure_ascii=False)

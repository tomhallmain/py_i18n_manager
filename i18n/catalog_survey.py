"""One LLM request per target locale about how its existing translations were made.

The model names the translation used for each term, the form of address and noticeable habits.
Each request to a model stands alone, so the parts of the answer that concern a text are added
to the prompt that translates it. The code chooses the terms, and accepts a term's translation
only if it occurs in an existing translation of a text with that term.
"""

import json
import os
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

from lib.llm.json_extract import extract_json_object, find_key
from utils.logging_setup import get_logger
from utils.translations import _

from .translation_examples import TranslationExamples, significant_words, word_forms

logger = get_logger("catalog_survey")

MIN_TRANSLATIONS = 10
MAX_TERMS = 30
PAIRS_PER_TERM = 3
# Pairs that address the user, to show the form of address.
MAX_ADDRESS_PAIRS = 8
# Limit for all pairs in one request, in characters.
MAX_PAIRS_LENGTH = 6000
MAX_HABITS = 3
MAX_HABIT_LENGTH = 150
MAX_TERMS_PER_TEXT = 10
# Translations that start with this many equal letters, and at least half of the shorter one,
# are forms or compounds of one word.
MIN_COMMON_START = 5

ADDRESS_FORMAL = "formal"
ADDRESS_INFORMAL = "informal"
ADDRESS_MIXED = "mixed"
ADDRESS_UNCLEAR = "unclear"
_ADDRESS_VALUES = (ADDRESS_FORMAL, ADDRESS_INFORMAL, ADDRESS_MIXED, ADDRESS_UNCLEAR)

# Marks a remark about the catalog's flaws, which says nothing about how to translate.
_CRITICISM = re.compile(
    r"\b(inconsisten\w*|misspell\w*|typos?|mistakes?|sometimes|var(y|ies)|versus)\b", re.IGNORECASE
)
_ADDRESSES_USER = re.compile(r"\b(you|your|please)\b", re.IGNORECASE)

_PROMPT = """These are existing translations into {locale} from one software application. New translations have to match them. Report only what these translations show.

Return a JSON object with these keys:
- "terms": an object with an entry for each term listed below. The value is a list of the {locale} translations used for that term, copied exactly as they appear. Give the translation of the term itself, not of a longer word or phrase that contains it. Leave out terms without a clear translation.
- "address": how the user is addressed: "formal", "informal", "mixed" or "unclear".
- "habits": a list of at most {max_habits} short English sentences about habits that new translations should follow, such as the verb form on buttons or words left in the source language. Do not mention errors or inconsistencies. Use an empty list if there are none.

Terms: {terms}

Existing translations:
{pairs}

Return only the JSON object, no additional text."""


class Term(NamedTuple):
    word: str
    translation: str
    # Other translations of the term that occur in the catalog.
    alternatives: Tuple[str, ...] = ()


@dataclass
class LocaleSurvey:
    """What is known about the existing translations of one locale."""

    locale: str
    address: str = ADDRESS_UNCLEAR
    habits: List[str] = field(default_factory=list)
    terms: Dict[str, Term] = field(default_factory=dict)  # by word stem

    def text_for(self, source_text: str) -> str:
        """Lines for the prompt that translates ``source_text``; empty if nothing applies."""
        lines = []
        if self.address in (ADDRESS_FORMAL, ADDRESS_INFORMAL):
            lines.append(f"- Form of address: {self.address}")
        lines.extend(f"- {habit}" for habit in self.habits)
        terms = [self.terms[stem] for stem in word_forms(source_text) if stem in self.terms]
        if terms:
            lines.append("- Terms: " + "; ".join(
                f"{_quote(term.word)} -> {_quote(term.translation)}" for term in terms[:MAX_TERMS_PER_TEXT]
            ))
        if not lines:
            return ""
        label = f"Conventions of the existing {self.locale} translations, to follow where the meaning is the same:"
        return "\n".join([label, *lines])


class CatalogSurvey:
    """Asks about the locales of a batch and keeps the verified answers.

    ``missing_texts`` maps each target locale to the source texts that have no translation.
    ``examples`` is searched, so the rule that one thread uses it at a time applies here too.
    """

    def __init__(self, examples: TranslationExamples, missing_texts: Mapping[str, Sequence[str]]):
        self._examples = examples
        self._missing_texts = {
            locale: list(texts) for locale, texts in missing_texts.items()
            if examples.has_translations(locale, MIN_TRANSLATIONS)
        }
        self.results: Dict[str, LocaleSurvey] = {}

    @property
    def locales(self) -> List[str]:
        """Locales with enough existing translations; one request is made for each."""
        return list(self._missing_texts)

    def run(self, locale: str, generate: Callable[[str], str]) -> None:
        """Ask about ``locale``. Raises what ``generate`` raises, and ValueError without JSON."""
        terms, pairs = self._select(locale)
        if not pairs:
            return
        prompt = _PROMPT.format(
            locale=locale,
            max_habits=MAX_HABITS,
            terms=json.dumps(list(terms.values()), ensure_ascii=False),
            pairs="\n".join(f"- {_quote(source)} -> {_quote(text)}" for source, text in pairs),
        )
        answer = extract_json_object(generate(prompt))
        if answer is None:
            raise ValueError(_("The LLM response contains no JSON object"))
        self.results[locale] = self._verified(locale, terms, answer)

    def text_for(self, source_text: str, locales: Sequence[str]) -> str:
        """Conventions that apply to ``source_text`` in ``locales``."""
        texts = (self.results[loc].text_for(source_text) for loc in locales if loc in self.results)
        return "\n".join(text for text in texts if text)

    def _select(self, locale: str) -> Tuple[Dict[str, str], List[Tuple[str, str]]]:
        """Terms (stem -> word) that are in missing and in translated texts, and pairs with them."""
        counts: Counter = Counter()
        forms: Dict[str, Counter] = defaultdict(Counter)
        for text in self._missing_texts[locale]:
            for stem, form in word_forms(text).items():
                counts[stem] += 1
                forms[stem][form] += 1

        terms: Dict[str, str] = {}
        pairs: Dict[Tuple[str, str], None] = {}
        length = 0

        def add(candidates) -> bool:
            nonlocal length
            added = False
            for pair in candidates:
                size = len(pair[0]) + len(pair[1])
                if pair not in pairs:
                    if length + size > MAX_PAIRS_LENGTH:
                        continue
                    pairs[pair] = None
                    length += size
                added = True
            return added

        # Before the terms, so that the length limit does not leave them out.
        add(self._examples.pairs(locale, MAX_ADDRESS_PAIRS, _ADDRESSES_USER.search))
        ranking = sorted(counts, key=lambda s: (-counts[s], -self._examples.count_with_word(s), s))
        for stem in ranking:
            if len(terms) == MAX_TERMS:
                break
            if add(self._examples.pairs_with_word(stem, locale, PAIRS_PER_TERM)):
                terms[stem] = forms[stem].most_common(1)[0][0]
        if not pairs:
            add(self._examples.pairs(locale, MIN_TRANSLATIONS))
        return terms, list(pairs)

    def _verified(self, locale: str, terms: Mapping[str, str], answer: dict) -> LocaleSurvey:
        result = LocaleSurvey(locale)
        address = str(_value(answer, "address") or "").strip().lower()
        if address in _ADDRESS_VALUES:
            result.address = address

        habits = _value(answer, "habits")
        for habit in habits if isinstance(habits, list) else [habits]:
            habit = " ".join(habit.split()) if isinstance(habit, str) else ""
            if not habit or len(habit) > MAX_HABIT_LENGTH or _CRITICISM.search(habit):
                continue
            if len(result.habits) < MAX_HABITS:
                result.habits.append(habit)

        ignored = []
        answered = _value(answer, "terms")
        for word, translations in answered.items() if isinstance(answered, dict) else ():
            stem = next((s for s in significant_words(str(word)) if s in terms), None)
            if stem is None or stem in result.terms:
                continue
            term = self._verified_term(terms[stem], stem, locale, translations)
            if term:
                result.terms[stem] = term
            else:
                ignored.append(terms[stem])
        if ignored:
            logger.info(_("Ignored the LLM's {0} translation of terms not found in the catalog: {1}").format(
                locale, ", ".join(ignored),
            ))
        return result

    def _verified_term(self, word: str, stem: str, locale: str, answered) -> Optional[Term]:
        """The answered translation found most in the catalog; None if none of them is found."""
        existing = [text for _source, text in self._examples.pairs_with_word(stem, locale)]
        found: Counter = Counter()
        seen: Set[str] = set()
        for text in answered if isinstance(answered, list) else [answered]:
            text = text.strip() if isinstance(text, str) else ""
            if text and text.casefold() not in seen:
                seen.add(text.casefold())
                count = sum(_contains_term(translation, text) for translation in existing)
                if count:
                    found[text] = count
        if not found:
            return None
        best = found.most_common(1)[0][0]
        others = tuple(text for text in found if not _same_word(best, text))
        return Term(word, best, others)

    def report(self) -> str:
        """The verified answers for the user; empty if there are none."""
        address_names = {
            ADDRESS_FORMAL: _("formal"),
            ADDRESS_INFORMAL: _("informal"),
            ADDRESS_MIXED: _("inconsistent"),
            ADDRESS_UNCLEAR: _("not recognizable"),
        }
        sections = []
        for locale, result in self.results.items():
            lines = [locale, _("Form of address: {0}").format(address_names[result.address])]
            if result.habits:
                lines.append(_("Habits (as described by the LLM, not verified):"))
                lines.extend(f"  - {habit}" for habit in result.habits)
            if result.terms:
                lines.append(_("Terms:"))
            for term in result.terms.values():
                line = f"  {term.word} \u2192 {term.translation}"
                if term.alternatives:
                    line += "  " + _("(inconsistent, also: {0})").format(", ".join(term.alternatives))
                lines.append(line)
            sections.append("\n".join(lines))
        return "\n\n".join(sections)


def _contains_term(translation: str, term: str) -> bool:
    """Whether ``term`` occurs in ``translation``, ignoring case.

    Short Latin terms have to start or end at a word boundary, as they can be part of any word.
    Longer ones can be anywhere, as in compounds.
    """
    translation, term = translation.casefold(), term.casefold()
    if len(term) >= 4 or not term.isascii():
        return term in translation
    escaped = re.escape(term)
    return re.search(rf"(?<!\w){escaped}|{escaped}(?!\w)", translation) is not None


def _same_word(first: str, second: str) -> bool:
    """Whether one is an inflected or compound form of the other, or both are of a third word."""
    first, second = first.casefold(), second.casefold()
    common = len(os.path.commonprefix([first, second]))
    return first in second or second in first or common >= max(MIN_COMMON_START, min(len(first), len(second)) / 2)


def _value(answer: dict, key: str):
    found = find_key(answer, key)
    return None if found is None else answer[found]


def _quote(text: str) -> str:
    return json.dumps(text, ensure_ascii=False)

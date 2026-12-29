"""Context about a message for LLM translation prompts.

The labels are part of the prompt, which is English throughout, so they are not translated.
"""

import json
from typing import Iterable, Mapping, Optional, Sequence, Tuple

from .project_rules import ProjectRules, for_locale
from .protected_text import find_protected_spans
from .translation_group import TranslationGroup

MAX_OCCURRENCES = 3


def _join_distinct(texts: Iterable, separator: str) -> str:
    """Non-empty texts, each on one line and without repeats."""
    lines = (" ".join(str(text or "").split()) for text in texts)
    return separator.join(dict.fromkeys(line for line in lines if line))


def _format_occurrences(occurrences) -> str:
    """``path:line`` references, without repeats, up to :data:`MAX_OCCURRENCES`."""
    references = [f"{path}:{line}" if line else str(path) for path, line in occurrences or ()]
    return ", ".join(list(dict.fromkeys(references))[:MAX_OCCURRENCES])


def build_prompt_context(groups: Sequence[TranslationGroup], source_text: str) -> Optional[str]:
    """What the catalog knows about a message, one labelled line per fact; None if nothing.

    ``groups`` are all entries that will receive the translation: more than one if entries with
    the same text were combined.

    The key is included only where it differs from the source text, as it does for key-based
    formats such as Rails YAML.
    """
    keys = [g.key.msgid for g in groups if g.key.msgid != source_text]
    facts = (
        ("Translation key", _join_distinct(keys, ", ")),
        ("Message context", _join_distinct((g.message_context for g in groups), ", ")),
        ("Resource bundle", _join_distinct((g.key.context for g in groups if g.context_is_bundle), ", ")),
        ("Translator comment", _join_distinct((g.usage_comment for g in groups), " / ")),
        ("Translator note", _join_distinct((g.tcomment for g in groups), " / ")),
        ("Used in", _format_occurrences([ref for g in groups for ref in g.occurrences or ()])),
    )
    return "\n".join(f"{label}: {value}" for label, value in facts if value) or None


def _quoted(texts: Iterable[str]) -> str:
    return ", ".join(json.dumps(text, ensure_ascii=False) for text in texts)


def build_rules_context(rules: ProjectRules, source_text: str, locales: Sequence[str]) -> Optional[str]:
    """The project's rules that apply to a message, one per line; None if there are none.

    Texts to keep unchanged include the built-in kinds, such as command line options.
    """
    spans = find_protected_spans(source_text, rules.protected_patterns)
    protected = dict.fromkeys(source_text[start:end] for start, end in spans)
    lines = [f"- Keep unchanged: {_quoted(protected)}"] if protected else []
    for locale in locales:
        style = for_locale(rules.styles, locale)
        if style and style.address:
            lines.append(f"- Form of address in {locale}: {_quoted([style.address])}")
    for term in rules.terms_in(source_text):
        facts = [f"meaning: {term.note}"] if term.note else []
        for locale in locales:
            translation = for_locale(term.translations, locale)
            avoid = for_locale(term.avoid, locale)
            if translation:
                facts.append(f"{locale}: {_quoted([translation])}")
            if avoid:
                facts.append(f"not in {locale}: {_quoted(avoid)}")
        if facts:
            lines.append(f"- Term {_quoted([term.source])}: " + "; ".join(facts))
    if not lines:
        return None
    return "\n".join([
        "Project rules, to be followed even where existing translations differ:", *lines
    ])


# What is wrong with an answer, by the check ids of i18n.translation_checks.
_PROBLEMS = {
    "unicode": "it has escape sequences or broken characters",
    "placeholders": "its placeholders differ from the source text",
    "protected_text": "it changes command line options, file names or other text that has to stay as it is",
    "escaped_quotes": "it has a backslash before a quote",
    "foreign_letters": "it has letters from a script that the language does not use",
    "braces": "its brackets differ from the source text",
    "outer_spaces": "it starts or ends with different spaces than the source text",
    "newlines": "its line breaks differ from the source text",
    "character_set": "it is not written in the script of the language",
}


def build_correction_context(answers: Mapping[str, Tuple[str, Sequence[str]]]) -> str:
    """Why earlier answers were rejected. ``answers``: locale -> text and check ids of its errors."""
    return "\n".join([
        "Earlier answers were rejected. Translate again without these errors:",
        *(
            f"- {locale}: {_quoted([text])}: " + "; ".join(_PROBLEMS.get(check, check) for check in checks)
            for locale, (text, checks) in answers.items()
        ),
    ])


def join_context(*parts: Optional[str]) -> Optional[str]:
    """Non-empty parts of a prompt context, one below the other; None if there are none."""
    return "\n".join(part for part in parts if part) or None


def format_context_for_prompt(context: Optional[str]) -> str:
    """Value of the ``{context}`` prompt variable; empty without context."""
    if not context:
        return ""
    return f"Context (for reference only, do not translate it):\n{context}"

"""Context about a message for LLM translation prompts.

The labels are part of the prompt, which is English throughout, so they are not translated.
"""

from typing import Iterable, Optional, Sequence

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


def join_context(*parts: Optional[str]) -> Optional[str]:
    """Non-empty parts of a prompt context, one below the other; None if there are none."""
    return "\n".join(part for part in parts if part) or None


def format_context_for_prompt(context: Optional[str]) -> str:
    """Value of the ``{context}`` prompt variable; empty without context."""
    if not context:
        return ""
    return f"Context (for reference only, do not translate it):\n{context}"

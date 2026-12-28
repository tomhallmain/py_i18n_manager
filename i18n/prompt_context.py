"""Context about a message for LLM translation prompts.

The labels are part of the prompt, which is English throughout, so they are not translated.
"""

from typing import Optional

from .translation_group import TranslationGroup

MAX_OCCURRENCES = 3


def _single_line(text) -> str:
    return " ".join(str(text or "").split())


def _format_occurrences(occurrences) -> str:
    """``path:line`` references, without repeats, up to :data:`MAX_OCCURRENCES`."""
    references = [f"{path}:{line}" if line else str(path) for path, line in occurrences or ()]
    return ", ".join(list(dict.fromkeys(references))[:MAX_OCCURRENCES])


def build_prompt_context(group: TranslationGroup, source_text: str) -> Optional[str]:
    """What the catalog knows about a message, one labelled line per fact; None if nothing.

    The key is included only where it differs from the source text, as it does for key-based
    formats such as Rails YAML.
    """
    msgid = group.key.msgid
    facts = (
        ("Translation key", msgid if msgid != source_text else ""),
        ("Message context", _single_line(group.key.context)),
        ("Translator comment", _single_line(group.usage_comment)),
        ("Translator note", _single_line(group.tcomment)),
        ("Used in", _format_occurrences(group.occurrences)),
    )
    return "\n".join(f"{label}: {value}" for label, value in facts if value) or None


def format_context_for_prompt(context: Optional[str]) -> str:
    """Value of the ``{context}`` prompt variable; empty without context."""
    if not context:
        return ""
    return f"Context (for reference only, do not translate it):\n{context}"

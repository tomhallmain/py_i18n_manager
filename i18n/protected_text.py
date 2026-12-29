"""Parts of a text that a translation must keep unchanged: options, commands, file names.

``extra_patterns`` are the project's own, in addition to the built-in ones.
"""

import re
from collections import Counter
from typing import List, Pattern, Sequence, Tuple

_PROTECTED_PATTERNS = tuple(re.compile(pattern) for pattern in (
    # Text in backticks
    r"`[^`\n]+`",
    # Command line options: --no-build
    r"(?<![A-Za-z0-9_\-/])--[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*",
    # Assignments: EDITOR="code --wait". Capitals only, since HTML attributes such as
    # title="…" can hold text to translate.
    r"(?<![A-Za-z0-9_])[A-Z][A-Z0-9_]*=(?:\"[^\"\n]*\"|'[^'\n]*')",
    # Tables in configuration files: [tool.app]. The dot or underscore tells them apart
    # from ordinary words in brackets.
    r"\[[A-Za-z0-9]+(?:[._][A-Za-z0-9_\-]+)+\]",
    # Environment variables: $HOME, MY_PATH. Placeholders ({MY_NAME}, %(MY_NAME)s) have
    # their own check.
    r"(?<![A-Za-z0-9_{])(?<!%\()(?:\$[A-Z][A-Z0-9_]*|[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)(?![A-Za-z0-9_])",
    # File names, with or without folders: config/settings.yml
    r"(?<![A-Za-z0-9_.\-/\\*%])(?:\.{0,2}/)?(?:[A-Za-z0-9_\-.]+/)*[A-Za-z0-9_\-.]*[A-Za-z0-9_]"
    r"\.(?:toml|ya?ml|json|py|txt|md|po|pot|mo|cfg|ini|properties|csv|tsv|html|css|js|ts|sh|bat"
    r"|exe|log|xml|rb|java)(?![A-Za-z0-9_])",
))


def find_protected_spans(text: str, extra_patterns: Sequence[Pattern[str]] = ()) -> List[Tuple[int, int]]:
    """Start and end of each protected part, in text order. Of overlapping parts the longest counts."""
    candidates = [
        match.span()
        for pattern in (*_PROTECTED_PATTERNS, *extra_patterns)
        for match in pattern.finditer(text or "")
        if match.group()
    ]
    candidates.sort(key=lambda span: (span[0] - span[1], span[0]))
    spans: List[Tuple[int, int]] = []
    for start, end in candidates:
        if all(end <= other_start or start >= other_end for other_start, other_end in spans):
            spans.append((start, end))
    return sorted(spans)


def _protected_texts(original: str, extra_patterns: Sequence[Pattern[str]]) -> Counter:
    return Counter(original[start:end] for start, end in find_protected_spans(original, extra_patterns))


def keeps_protected_text(
    original: str, translation: str, extra_patterns: Sequence[Pattern[str]] = ()
) -> bool:
    """Whether each protected part of the original is in the translation, unchanged and as often."""
    # Longest first, so that `--no` is not counted inside `--no-build`.
    for part, count in sorted(_protected_texts(original, extra_patterns).items(), key=lambda item: -len(item[0])):
        if translation.count(part) != count:
            return False
        translation = translation.replace(part, " ")
    return True


def remove_protected_text(
    original: str, translation: str, extra_patterns: Sequence[Pattern[str]] = (), replacement: str = " "
) -> str:
    """The translation with *replacement* for each protected part of the original."""
    for part in sorted(_protected_texts(original, extra_patterns), key=len, reverse=True):
        translation = translation.replace(part, replacement)
    return translation

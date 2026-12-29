"""Hints about characters that are easy to miss: hyphens, and spacing and width of punctuation."""

import re

from .project_rules import WIDTH_FULL, WIDTH_HALF, Style
from .text_scrub import scrub_dynamic_segments

NON_BREAKING_HYPHEN = "\u2011"

_CJK = "\u3040-\u30ff\u3400-\u9fff"
# Half-width marks next to a CJK character. A dot can also start a file extension or an ellipsis.
_HALF_WIDTH_MARKS = re.compile(rf"[{_CJK}](?:[,!?:;()]|\.(?![A-Za-z0-9.]))|[()][{_CJK}]")
# Without the ideographic comma and full stop, which have no half-width form in use.
_FULL_WIDTH_MARKS = re.compile("[！？：；，．（）]")
_ENTITY = re.compile(r"&#?\w+;")


def adds_non_breaking_hyphen(original: str, text: str) -> bool:
    return NON_BREAKING_HYPHEN in text and NON_BREAKING_HYPHEN not in original


def breaks_punctuation_style(text: str, style: Style) -> bool:
    """Whether the spacing or width of punctuation differs from what the project's rules set."""
    text = _ENTITY.sub("x", scrub_dynamic_segments(text))
    if style.space_before_punctuation:
        # Only marks at the end of a word: not in 10:30 or https://
        space = re.escape(style.space_before_punctuation)
        if re.search(rf"(?<=.)(?<!{space})(?<![:;!?(])[:;!?]+(?=$|[\s»”\")])", text):
            return True
    if style.punctuation_width == WIDTH_FULL:
        return bool(_HALF_WIDTH_MARKS.search(text))
    if style.punctuation_width == WIDTH_HALF:
        return bool(_FULL_WIDTH_MARKS.search(text))
    return False

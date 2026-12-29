"""Finding the earlier version of a message whose source text was changed slightly."""

from difflib import SequenceMatcher
from typing import Iterable, List, Sequence

from i18n.translation_group import TranslationGroup

MIN_SIMILARITY = 0.8


def link_former_messages(groups: Iterable[TranslationGroup], locales: Sequence[str]) -> None:
    """Set ``former`` of each message that lacks a translation to the most similar removed message.

    A message has a removed one as its former version only if both have the same context and the
    removed one has a translation that is missing.
    """
    groups = list(groups)
    removed = [group for group in groups if not group.is_in_base]
    for group in groups:
        group.former = None
        if not group.is_in_base or not removed:
            continue
        missing = [locale for locale in group.get_missing_locales(locales) if locale != group.default_locale]
        candidates = [
            former for former in removed
            if former.key.context == group.key.context
            and any(former.value_as_text(former.values.get(locale)).strip() for locale in missing)
        ]
        group.former = _most_similar(group.key.msgid, candidates)


def _most_similar(msgid: str, candidates: List[TranslationGroup]) -> TranslationGroup | None:
    # Without autojunk=False, frequent letters would be ignored in texts of 200 characters or more.
    matcher = SequenceMatcher(autojunk=False)
    matcher.set_seq2(msgid)
    best, best_ratio = None, MIN_SIMILARITY
    for candidate in candidates:
        matcher.set_seq1(candidate.key.msgid)
        # The first two are fast upper bounds of the third.
        if (
            matcher.real_quick_ratio() >= best_ratio and matcher.quick_ratio() >= best_ratio
            and (ratio := matcher.ratio()) >= best_ratio and (best is None or ratio > best_ratio)
        ):
            best, best_ratio = candidate, ratio
    return best

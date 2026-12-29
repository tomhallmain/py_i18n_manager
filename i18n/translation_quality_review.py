"""Advisory translation quality review: built-in heuristics, project rules, LLM batching.

Built-in signals are collected per :class:`~i18n.translation_group.TranslationGroup` and aggregated
into :class:`~i18n.invalid_translation_groups.TranslationQualityFindings` when
:data:`~i18n.translation_manager_results.TranslationAction.QUALITY_REVIEW` runs.

Per-project settings (see :class:`utils.settings_manager.SettingsManager`): excluded msgids
and LLM catalog token budget per batch. Protected texts, terms and custom rules come from the
project's rules file (see :mod:`i18n.project_rules`).
"""

from __future__ import annotations

import math
import re
from typing import AbstractSet, Dict, List, Optional, Sequence, TYPE_CHECKING

from i18n.quote_styles import (
    QuoteStyle,
    compute_dominant_quote_style_by_locale,
    default_valid_quote_style,
    detect_translation_quote_style,
)
from i18n.stop_character_utils import translation_has_stop_inconsistency_vs_source
from utils.globals import QualityHeuristicKind
from utils.logging_setup import get_logger
from utils.translations import _
from utils.utils import Utils

if TYPE_CHECKING:
    from utils.settings_manager import SettingsManager

from .character_checks import adds_non_breaking_hyphen, breaks_punctuation_style
from .invalid_translation_groups import QualityReviewFinding, TranslationQualityFindings
from .project_rules import CustomRule, ProjectRules, for_locale, whole_text_pattern
from .protected_text import keeps_protected_text, remove_protected_text
from .script_utils import is_latin_char
from .text_scrub import scrub_dynamic_segments
from .translation_group import TranslationGroup, TranslationKey
from .valid_exclusions_by_language import (
    EN_SHARED_IDENTICAL_TERMS_BY_LANGUAGE,
    GLOBALLY_SHARED_IDENTICAL_VALUES,
    base_language,
    get_unapproved_locale_remainder,
    is_allowed_cross_locale_identical_cluster,
    is_globally_shared_identical_value,
)



logger = get_logger("translation_quality_review")
_DEBUG_MIXED_SCRIPT_PROBE = ""
_DEBUG_MIXED_SCRIPT_KEY = ""


def _should_debug_probe(mid: str, text: str) -> bool:
    if (mid or "").strip() != _DEBUG_MIXED_SCRIPT_KEY:
        return False
    hay = (text or "").casefold()
    if _DEBUG_MIXED_SCRIPT_PROBE.casefold() in hay:
        return True
    # Common confusable variant from current debugging examples.
    return "если вы сбросите mfa, еe можно снова настроить".casefold() in hay


def _debug_heuristic_probe(mid: str, loc: str, tstrip: str, latin_ignore_patterns: Sequence[str]) -> None:
    if not _should_debug_probe(mid, tstrip):
        return
    run_hit = _has_significant_latin_run(tstrip, latin_ignore_patterns)
    mixed_hit = _has_mixed_script_latin_leakage(tstrip, latin_ignore_patterns)
    scrubbed = scrub_dynamic_segments(tstrip)
    scrubbed = _apply_latin_ignore_patterns(scrubbed, latin_ignore_patterns)
    logger.warning(
        "[QUALITY-DEBUG] key=%r locale=%r non_latin_locale=%s run_hit=%s mixed_hit=%s ignore_patterns=%r text=%r scrubbed=%r",
        mid,
        loc,
        Utils.is_non_latin_script_locale(loc),
        run_hit,
        mixed_hit,
        list(latin_ignore_patterns),
        tstrip,
        scrubbed,
    )


def _grouped_locale_finding(
    key_msgid: str,
    key_context: str,
    signal: QualityHeuristicKind,
    matching_locales: List[str],
) -> Optional[QualityReviewFinding]:
    """One group-level finding covering every locale that independently triggered ``signal``.

    Mirrors the IDENTICAL_TO_DEFAULT / IDENTICAL_TO_NONDEFAULT shape (``locale=""``, locales
    listed in ``notes``) so a heuristic that legitimately fires the same way across many locales
    of one group (e.g. every CJK locale still containing an untranslated Latin term) produces one
    row instead of one row per locale. The UI already resolves ``locale=""`` + ``notes`` findings
    by falling back to the first listed locale (see ``_build_heuristic_rows``).
    """
    if not matching_locales:
        return None
    return QualityReviewFinding(
        key_msgid=key_msgid,
        key_context=key_context,
        locale="",
        signal=signal,
        notes=", ".join(sorted(matching_locales)),
    )


def collect_findings_for_group(
    group: TranslationGroup,
    default_locale: str,
    locales: List[str],
    latin_ignore_patterns: Sequence[str] = (),
    use_builtin_exclusions: bool = True,
    rules: ProjectRules = ProjectRules(),
) -> List[QualityReviewFinding]:
    """Return advisory findings for one translation group (built-in heuristics only)."""
    findings: List[QualityReviewFinding] = []
    ctx = group.key.context or ""
    mid = group.key.msgid
    base = (group.get_translation(default_locale) or "").strip()

    protected_text_locales: List[str] = []
    latin_in_cjk_locales: List[str] = []
    latin_mixed_script_locales: List[str] = []
    stop_char_inconsistency_locales: List[str] = []
    hyphen_locales: List[str] = []
    punctuation_locales: List[str] = []

    for loc in locales:
        if loc == default_locale:
            continue
        text = group.get_translation(loc)
        if not text or not text.strip():
            continue
        tstrip = text.strip()
        if not keeps_protected_text(base, tstrip, rules.protected_patterns):
            protected_text_locales.append(loc)
        elif adds_non_breaking_hyphen(base, tstrip):
            hyphen_locales.append(loc)
        style = for_locale(rules.styles, loc)
        if style and breaks_punctuation_style(tstrip, style):
            punctuation_locales.append(loc)
        # DEBUG PROBE DISABLED (keep helper method for quick future investigations):
        # if base_language(loc) == "ru":
        #     _debug_heuristic_probe(mid, loc, tstrip, latin_ignore_patterns)
        if Utils.is_non_latin_script_locale(loc):
            own_text = remove_protected_text(base, tstrip, rules.protected_patterns)
            own_text = _remove_latin_terms(own_text, loc, rules)
            scrubbed = _scrub_for_latin_checks(own_text, latin_ignore_patterns)
            if _scrubbed_has_significant_latin_run(scrubbed):
                latin_in_cjk_locales.append(loc)
            if _scrubbed_has_isolated_latin_letter(scrubbed):
                latin_mixed_script_locales.append(loc)

        if base and translation_has_stop_inconsistency_vs_source(base, tstrip, loc):
            stop_char_inconsistency_locales.append(loc)

    for signal, matching_locales in (
        (QualityHeuristicKind.PROTECTED_TEXT_CHANGED, protected_text_locales),
        (QualityHeuristicKind.LATIN_IN_CJK_LOCALE, latin_in_cjk_locales),
        (QualityHeuristicKind.LATIN_MIXED_SCRIPT_IN_NON_LATIN_LOCALE, latin_mixed_script_locales),
        (QualityHeuristicKind.STOP_CHARACTER_INCONSISTENCY, stop_char_inconsistency_locales),
        (QualityHeuristicKind.NON_BREAKING_HYPHEN, hyphen_locales),
        (QualityHeuristicKind.PUNCTUATION_STYLE, punctuation_locales),
    ):
        grouped = _grouped_locale_finding(mid, ctx, signal, matching_locales)
        if grouped is not None:
            findings.append(grouped)

    default_match = _finding_identical_to_default_for_group(
        group,
        locales,
        default_locale,
        latin_ignore_patterns,
        mid,
        ctx,
        use_builtin_exclusions=use_builtin_exclusions,
    )
    if default_match is not None:
        findings.append(default_match)

    nond = _finding_identical_to_nondefault_for_group(
        group,
        locales,
        default_locale,
        mid,
        ctx,
        use_builtin_exclusions=use_builtin_exclusions,
    )
    if nond is not None:
        findings.append(nond)

    findings.extend(_findings_high_english_ratio_stub(group, default_locale, locales))
    findings.extend(_glossary_findings(group, base, default_locale, locales, rules))
    return findings


# Scripts written without spaces between words, and Hangul, where particles follow a word directly.
_UNSPACED_SCRIPTS = "\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af"
_SPACED_LETTER = rf"[^\W\d_{_UNSPACED_SCRIPTS}]"


def _has_avoided_word(text: str, avoided: str, expected: Optional[str]) -> bool:
    """Whether *text* has *avoided* as a word, with an ending of up to two letters.

    An occurrence within *expected* does not count. In unspaced scripts any occurrence counts.
    """
    pattern = re.escape(avoided)
    if not re.search(f"[{_UNSPACED_SCRIPTS}]", avoided):
        pattern = rf"(?<!{_SPACED_LETTER}){pattern}{_SPACED_LETTER}{{0,2}}(?!{_SPACED_LETTER})"
    allowed = [m.span() for m in re.finditer(re.escape(expected), text, re.IGNORECASE)] if expected else []
    return any(
        not any(start <= m.start() and m.start() + len(avoided) <= end for start, end in allowed)
        for m in re.finditer(pattern, text, re.IGNORECASE)
    )


def _glossary_findings(
    group: TranslationGroup, base: str, default_locale: str, locales: Sequence[str], rules: ProjectRules
) -> List[QualityReviewFinding]:
    """One finding per term and locale. The set translation may be inflected or part of a compound."""
    findings: List[QualityReviewFinding] = []
    terms = rules.terms_in(base)
    if not terms:
        return findings
    for loc in locales:
        text = (group.get_translation(loc) or "").strip()
        if loc == default_locale or not text:
            continue
        own_text = remove_protected_text(base, text, rules.protected_patterns)
        for term in terms:
            expected = for_locale(term.translations, loc)
            details = []
            if expected and expected.casefold() not in text.casefold():
                details.append(_("\"{0}\" is not translated as \"{1}\".").format(term.source, expected))
            details.extend(
                _("\"{0}\" must not be used for \"{1}\".").format(avoided, term.source)
                for avoided in for_locale(term.avoid, loc) or ()
                if _has_avoided_word(own_text, avoided, expected)
            )
            if details:
                findings.append(QualityReviewFinding(
                    key_msgid=group.key.msgid,
                    key_context=group.key.context or "",
                    locale=loc,
                    signal=QualityHeuristicKind.GLOSSARY_TERM,
                    detail=" ".join(details),
                ))
    return findings


def _finding_identical_to_default_for_group(
    group: TranslationGroup,
    locales: List[str],
    default_locale: str,
    latin_ignore_patterns: Sequence[str],
    key_msgid: str,
    key_context: str,
    use_builtin_exclusions: bool = True,
) -> Optional[QualityReviewFinding]:
    """One group-level finding for non-default locales that copy the default locale text."""
    matching: List[str] = []
    base = (group.get_translation(default_locale) or "").strip()
    if not base:
        return None
    # Every candidate equals ``base``, so its scrubbed form is computed once (on first need).
    base_scrubbed: Optional[str] = None
    for loc in locales:
        if loc == default_locale:
            continue
        text = (group.get_translation(loc) or "").strip()
        if not text or text != base:
            continue
        if base_scrubbed is None:
            base_scrubbed = _scrub_for_latin_checks(base, latin_ignore_patterns)
        if not _is_allowed_identical_copy(
            default_locale, loc, text, latin_ignore_patterns,
            use_builtin_exclusions=use_builtin_exclusions,
            scrubbed=base_scrubbed,
        ):
            matching.append(loc)
    if not matching:
        return None
    return QualityReviewFinding(
        key_msgid=key_msgid,
        key_context=key_context,
        locale="",
        signal=QualityHeuristicKind.IDENTICAL_TO_DEFAULT,
        notes=", ".join(sorted(matching)),
    )


def _finding_identical_to_nondefault_for_group(
    group: TranslationGroup,
    locales: List[str],
    default_locale: str,
    key_msgid: str,
    key_context: str,
    use_builtin_exclusions: bool = True,
) -> Optional[QualityReviewFinding]:
    """One group-level finding when 2+ non-default locales share the same translation text."""
    base = (group.get_translation(default_locale) or "").strip()
    by_text: Dict[str, List[str]] = {}
    for loc in locales:
        if loc == default_locale:
            continue
        text = (group.get_translation(loc) or "").strip()
        if not text:
            continue
        if base and text == base:
            continue
        if use_builtin_exclusions and is_globally_shared_identical_value(text):
            continue
        by_text.setdefault(text, []).append(loc)

    clusters: List[List[str]] = []
    for text, locs in by_text.items():
        if len(locs) < 2:
            continue
        if use_builtin_exclusions and is_allowed_cross_locale_identical_cluster(locs, text):
            continue
        if use_builtin_exclusions:
            locs = get_unapproved_locale_remainder(locs, text)
            if len(locs) < 2:
                continue
        clusters.append(sorted(locs))
    if not clusters:
        return None

    clusters.sort(key=lambda locs: (-len(locs), locs[0]))
    notes = "; ".join(", ".join(locs) for locs in clusters)
    return QualityReviewFinding(
        key_msgid=key_msgid,
        key_context=key_context,
        locale="",
        signal=QualityHeuristicKind.IDENTICAL_TO_NONDEFAULT,
        notes=notes,
    )


_UI_LABEL_PAREN_SUFFIX = re.compile(r"\s*\((?=[^)]*[A-Za-z])[^)]*\)")


def _strip_ui_label_parentheticals(text: str) -> str:
    """Remove sort/filter parentheticals such as ``(A-Z)`` after shared-term stripping."""
    return _UI_LABEL_PAREN_SUFFIX.sub("", text).strip()


def _strip_allowed_shared_terms(
    text: str, terms: frozenset[str], *, case_insensitive: bool = True
) -> str:
    scrubbed = text
    flags = re.IGNORECASE if case_insensitive else 0
    for term in sorted(terms, key=len, reverse=True):
        scrubbed = re.sub(rf"\b{re.escape(term)}\b", "", scrubbed, flags=flags)
    return scrubbed


def _is_allowed_identical_copy(
    default_locale: str,
    locale: str,
    text: str,
    latin_ignore_patterns: Sequence[str] = (),
    use_builtin_exclusions: bool = True,
    scrubbed: Optional[str] = None,
) -> bool:
    """True when copying the default locale text is expected for this locale/value.

    ``scrubbed`` is ``text`` already passed through :func:`_scrub_for_latin_checks` with the
    same ``latin_ignore_patterns``; computed here when omitted.
    """
    if use_builtin_exclusions and is_globally_shared_identical_value(text):
        return True

    allowed_lang: frozenset[str] = frozenset()
    if use_builtin_exclusions and base_language(default_locale) == "en":
        allowed_lang = EN_SHARED_IDENTICAL_TERMS_BY_LANGUAGE.get(
            base_language(locale), frozenset()
        )

    normalized = (text or "").strip().lower()
    if normalized in allowed_lang:
        return True

    if scrubbed is None:
        scrubbed = _scrub_for_latin_checks(text or "", latin_ignore_patterns)

    # Allow if user-configured Latin-ignore patterns account for all Latin characters.
    if not _contains_latin_letter(scrubbed):
        return True

    remaining = scrubbed
    if use_builtin_exclusions:
        remaining = _strip_allowed_shared_terms(remaining, GLOBALLY_SHARED_IDENTICAL_VALUES)
        remaining = _strip_allowed_shared_terms(remaining, allowed_lang)
    remaining = _strip_ui_label_parentheticals(remaining)
    return not _contains_latin_letter(remaining)


def _apply_latin_ignore_patterns(text: str, patterns: Sequence[str]) -> str:
    scrubbed = text
    for pat in patterns:
        p = (pat or "").strip()
        if not p:
            continue
        try:
            scrubbed = re.sub(p, "", scrubbed)
        except re.error:
            # Invalid user regex should not break quality review.
            continue
    return scrubbed


def _scrub_for_latin_checks(text: str, latin_ignore_patterns: Sequence[str]) -> str:
    """Strip the parts of ``text`` whose Latin letters are not translation content.

    Shared input preparation for the Latin heuristics and :func:`_is_allowed_identical_copy`:

    1. :func:`~i18n.text_scrub.scrub_dynamic_segments` removes placeholders and markup
       (``{name}`` including nested braces, ``%{name}``, printf forms such as ``%s`` /
       ``%(name)s`` / ``%1$s``, and ``<tag>`` / ``</tag>``), which are Latin by nature.
    2. Each project Latin-ignore pattern (user regexes, e.g. a product name or ``MFA``) is
       removed with ``re.sub``. Blank patterns are skipped, and an invalid regex is skipped
       silently so one bad setting cannot break the review.

    Matches are deleted, not replaced with a separator, so the text on either side becomes
    adjacent: ``x{name}y`` scrubs to ``xy``, a two-letter run rather than two isolated letters.
    """
    return _apply_latin_ignore_patterns(scrub_dynamic_segments(text), latin_ignore_patterns)


def _remove_latin_terms(text: str, locale: str, rules: ProjectRules) -> str:
    """Drop the glossary terms that the project's rules keep in Latin letters in *locale*."""
    for term in rules.terms:
        translation = for_locale(term.translations, locale)
        if translation and _contains_latin_letter(translation):
            text = whole_text_pattern(translation, re.IGNORECASE).sub(" ", text)
    return text


def _contains_latin_letter(text: str) -> bool:
    for ch in text:
        if is_latin_char(ch):
            return True
    return False


def _has_latin_sequence(text: str, minimum_length: int) -> bool:
    run = 0
    for ch in text:
        if is_latin_char(ch):
            run += 1
            if run >= minimum_length:
                return True
        else:
            run = 0
    return False


def _scrubbed_has_isolated_latin_letter(text: str) -> bool:
    """True if ``text`` contains a Latin letter with no Latin letter directly on either side.

    Targets single Latin letters leaking into non-Latin text, such as a Latin look-alike in
    place of a native letter: Latin ``c`` for Cyrillic ``с`` in ``войдите c новым``, Latin
    ``B`` for Cyrillic ``В`` in ``Bсего``, or Latin ``e`` after Cyrillic ``е`` in ``еe``.
    Look-alikes render the same as the native letter, so they are not visible by eye.

    Only the immediately adjacent characters are examined. "Not Latin" means anything for
    which :func:`~i18n.script_utils.is_latin_char` is False: non-Latin letters, digits,
    whitespace, punctuation, or the start/end of the string. So all of these match:

    - between non-Latin letters: ``абвxгде``
    - at a word boundary: ``x абв``, ``Bсего``
    - a standalone one-letter token between spaces or punctuation: ``абв (x) где``

    This deliberately does not require a non-Latin letter next to the Latin one, so a lone
    Latin letter anywhere in a non-Latin translation is flagged. Runs of two or more adjacent
    Latin letters (``xy``, ``MFA``) are never matched here; they are
    :func:`_scrubbed_has_significant_latin_run`'s concern, so the two heuristics split Latin
    content by run length and never both fire for the same letters.

    ``text`` must already be scrubbed with :func:`_scrub_for_latin_checks`; see there for how
    placeholder removal can merge letters into a run. The caller applies this only to
    non-Latin-script locales (:meth:`utils.utils.Utils.is_non_latin_script_locale`), and
    reports a match as
    :attr:`~utils.globals.QualityHeuristicKind.LATIN_MIXED_SCRIPT_IN_NON_LATIN_LOCALE`. In
    Latin-script text it would flag ordinary one-letter words such as ``a``, ``I`` or ``à``.
    """
    for i, ch in enumerate(text):
        if not is_latin_char(ch):
            continue
        left = text[i - 1] if i > 0 else ""
        right = text[i + 1] if i + 1 < len(text) else ""
        if not is_latin_char(left) and not is_latin_char(right):
            return True
    return False


def _scrubbed_has_significant_latin_run(text: str) -> bool:
    """True if ``text`` contains two or more adjacent Latin letters.

    Targets untranslated Latin words in a non-Latin translation: whole English words, short
    sequences such as ``GM`` or ``ee``, and Latin runs touching non-Latin letters. Accented
    Latin counts (``ação`` is a run). Single Latin letters are left to
    :func:`_scrubbed_has_isolated_latin_letter`.

    Brand names, acronyms and other Latin terms that legitimately stay untranslated (``MFA``)
    are matched too unless a project Latin-ignore pattern removes them first. ``text`` must
    already be scrubbed with :func:`_scrub_for_latin_checks`. The caller reports a match as
    :attr:`~utils.globals.QualityHeuristicKind.LATIN_IN_CJK_LOCALE`, applied to every
    non-Latin-script locale (:meth:`utils.utils.Utils.is_non_latin_script_locale`), not only
    CJK ones.
    """
    return _has_latin_sequence(text, 2)


def _has_significant_latin_run(text: str, latin_ignore_patterns: Sequence[str] = ()) -> bool:
    """Scrub raw ``text`` (:func:`_scrub_for_latin_checks`), then apply
    :func:`_scrubbed_has_significant_latin_run`. Callers that also need
    :func:`_has_mixed_script_latin_leakage` should scrub once and call both ``_scrubbed_*``
    forms directly, as :func:`collect_findings_for_group` does.
    """
    return _scrubbed_has_significant_latin_run(_scrub_for_latin_checks(text, latin_ignore_patterns))


def _has_mixed_script_latin_leakage(
    text: str, latin_ignore_patterns: Sequence[str] = ()
) -> bool:
    """Scrub raw ``text`` (:func:`_scrub_for_latin_checks`), then apply
    :func:`_scrubbed_has_isolated_latin_letter`. Reported as
    :attr:`~utils.globals.QualityHeuristicKind.LATIN_MIXED_SCRIPT_IN_NON_LATIN_LOCALE`.
    Callers that also need :func:`_has_significant_latin_run` should scrub once and call both
    ``_scrubbed_*`` forms directly, as :func:`collect_findings_for_group` does.
    """
    return _scrubbed_has_isolated_latin_letter(_scrub_for_latin_checks(text, latin_ignore_patterns))


def _findings_high_english_ratio_stub(
    group: TranslationGroup, default_locale: str, locales: List[str]
) -> List[QualityReviewFinding]:
    """Placeholder for English-ratio heuristic (thresholds and tokenization TBD)."""
    _ = (group, default_locale, locales)
    return []


def _effective_valid_quote_style(
    locale: str,
    overrides: Dict[str, str],
    dominant_by_locale: Dict[str, QuoteStyle],
) -> Optional[QuoteStyle]:
    """Resolve the quote style a locale is expected to use: project override, then the
    built-in per-language default, then (if neither is known) the locale's own dominant style
    as a fallback -- with no known "correct" answer, only internal consistency can be checked.
    """
    override = QuoteStyle.from_value(overrides.get(locale))
    if override is not None:
        return override
    built_in = default_valid_quote_style(locale)
    if built_in is not None:
        return built_in
    return dominant_by_locale.get(locale)


def collect_quote_style_findings(
    translations: Dict[TranslationKey, TranslationGroup],
    locales: Sequence[str],
    default_locale: str,
    quote_style_overrides: Optional[Dict[str, str]] = None,
    excluded_msgids: AbstractSet[str] = frozenset(),
    rules: ProjectRules = ProjectRules(),
) -> List[QualityReviewFinding]:
    """Flag translations whose quote characters don't match the locale's expected style.

    For each non-default locale, "expected style" is resolved by :func:`_effective_valid_quote_style`
    (project override > built-in per-language default > the locale's own catalog-wide dominant
    style as a last resort). A translation is flagged whenever its detected quote style differs
    from that expected style -- this covers both a locale-wide mismatch (the dominant style
    itself disagrees with the expected one, so every instance of it is flagged) and one-off
    outliers (a value using neither the dominant nor the expected style).
    """
    overrides = quote_style_overrides or {}
    dominant_by_locale = compute_dominant_quote_style_by_locale(
        translations, locales, default_locale, rules.protected_patterns
    )

    findings: List[QualityReviewFinding] = []
    for group in translations.values():
        if group.key.msgid in excluded_msgids:
            continue
        ctx = group.key.context or ""
        mid = group.key.msgid
        mismatched_locales: List[str] = []
        for loc in locales:
            if loc == default_locale:
                continue
            detected = detect_translation_quote_style(group, loc, default_locale, rules.protected_patterns)
            if detected is None:
                continue
            expected = _effective_valid_quote_style(loc, overrides, dominant_by_locale)
            if expected is None or detected == expected:
                continue
            mismatched_locales.append(loc)
        grouped = _grouped_locale_finding(
            mid, ctx, QualityHeuristicKind.QUOTE_STYLE_MISMATCH, mismatched_locales
        )
        if grouped is not None:
            findings.append(grouped)
    return findings


def collect_project_quality_findings(
    translations: Dict[TranslationKey, TranslationGroup],
    locales: Sequence[str],
    default_locale: str,
    excluded_msgids: AbstractSet[str] = frozenset(),
    latin_ignore_patterns: Sequence[str] = (),
    use_builtin_exclusions: bool = True,
    quote_style_overrides: Optional[Dict[str, str]] = None,
    rules: ProjectRules = ProjectRules(),
) -> TranslationQualityFindings:
    """Scan the full in-memory catalog for built-in advisory signals."""
    loc_list = list(locales)
    excluded = set(excluded_msgids)
    rows: List[QualityReviewFinding] = []
    for group in translations.values():
        rows.extend(
            group.collect_quality_review_findings(
                default_locale,
                loc_list,
                excluded,
                tuple(latin_ignore_patterns),
                use_builtin_exclusions=use_builtin_exclusions,
                rules=rules,
            )
        )
    rows.extend(
        collect_quote_style_findings(
            translations,
            loc_list,
            default_locale,
            quote_style_overrides=quote_style_overrides,
            excluded_msgids=excluded,
            rules=rules,
        )
    )
    rows.extend(run_custom_rules(translations, loc_list, default_locale, rules.custom_rules, excluded).findings)
    return TranslationQualityFindings(findings=rows)


def run_custom_rules(
    translations: Dict[TranslationKey, TranslationGroup],
    locales: Sequence[str],
    default_locale: str,
    rules: Sequence[CustomRule],
    excluded_msgids: AbstractSet[str] = frozenset(),
) -> TranslationQualityFindings:
    """Evaluate the ``[[rules]]`` of the project's rules file; one finding per entry and rule."""
    findings: List[QualityReviewFinding] = []
    for group in translations.values():
        if not rules or group.key.msgid in excluded_msgids:
            continue
        base = (group.get_translation(default_locale) or "").strip()
        for rule in rules:
            if not base or not rule.source.search(base):
                continue
            failed = []
            for loc in locales:
                if loc == default_locale or (rule.locales and not for_locale(dict.fromkeys(rule.locales, True), loc)):
                    continue
                text = (group.get_translation(loc) or "").strip()
                if text and (
                    (rule.require and not rule.require.search(text)) or (rule.forbid and rule.forbid.search(text))
                ):
                    failed.append(loc)
            if failed:
                findings.append(QualityReviewFinding(
                    key_msgid=group.key.msgid,
                    key_context=group.key.context or "",
                    locale="",
                    signal=QualityHeuristicKind.CUSTOM_RULE,
                    notes=", ".join(sorted(failed)),
                    detail=_("Rule not met: {0}").format(rule.name),
                ))
    return TranslationQualityFindings(findings=findings)


# --- LLM catalog prompts & batching -------------------------------------------

# Default token budget for the catalog TSV slice only (per batch). The per-key/all-locales LLM
# model (see SettingsManager.DEFAULT_LLM_MODEL_MULTI_LOCALE) is the one used for catalog review,
# and defaults to a large-context cloud model rather than a small local one, so this can afford to
# be generous -- a small budget here just means many more batches (and LLM round trips) than
# necessary. Lower this per-project in settings if you point catalog review at a smaller-context
# model.
DEFAULT_QUALITY_REVIEW_LLM_MAX_CATALOG_TOKENS = 16000


def estimate_llm_tokens(text: str) -> int:
    """Rough token estimate for mixed Latin / CJK / symbols (no external tokenizer).

    Uses conservative weights so batching stays safe on small-context and local models:
    ASCII alphanumerics ~4 chars/token; CJK and kana often ~1 char/token; other Unicode in between.
    Returns at least 1 for non-empty strings.
    """
    if not text:
        return 0
    acc = 0.0
    for ch in text:
        o = ord(ch)
        if o < 128:
            acc += 0.25
        elif (
            0x4E00 <= o <= 0x9FFF
            or 0x3040 <= o <= 0x30FF
            or 0x31F0 <= o <= 0x31FF
            or 0xAC00 <= o <= 0xD7AF
            or 0x1100 <= o <= 0x11FF
        ):
            acc += 1.0
        else:
            acc += 0.5
    return max(1, int(math.ceil(acc)))


LLM_CATALOG_REVIEW_SYSTEM_PROMPT = (
    "You are an expert software localization reviewer. Translation data is grouped into blocks "
    "separated by a blank line: every line in a block, including the first, is "
    "LOCALE<TAB>TEXT; the first line's locale is the default (source) locale, which also "
    "identifies the entry -- there is no separate key/id column. "
    "A header line may show default_locale=...\n"
    "Flag suspicious items only when justified: copy of default in non-default locales, "
    "glaring untranslated English in clearly localized contexts, broken placeholders, "
    "or inconsistent terminology. Be concise; reference the source text (or a short excerpt of "
    "it) and locale. Do not invent entries that are not in the batch."
)


def build_llm_catalog_user_prompt(batch_text: str, batch_index: int, batch_total: int) -> str:
    return (
        f"Review batch {batch_index + 1} of {batch_total}.\n"
        "Blocks are separated by a blank line. Every line in a block is LOCALE\\tTEXT, "
        "including the first (the default locale).\n\n"
        f"{batch_text}"
    )


def _clean_catalog_text(text: str, max_text_len: int = 480) -> str:
    escaped = (text or "").replace("\n", " ").replace("\t", " ")
    if len(escaped) > max_text_len:
        escaped = escaped[: max_text_len - 3] + "..."
    return escaped


def format_catalog_group_block(
    default_locale: str,
    default_text: str,
    locale_texts: Sequence[tuple[str, str]],
    max_text_len: int = 480,
) -> str:
    """Format one translation group as a block: the default locale on the first line, followed
    by one ``LOCALE<TAB>TEXT`` line per other locale -- every line, including the first, uses
    the same ``LOCALE<TAB>TEXT`` shape, so there is nothing special-cased for the LLM to parse.

    Gettext keys are typically the default-locale text itself, so this deliberately omits a
    separate key/msgid column -- repeating a (sometimes long) key on every single locale line
    wastes tokens for no benefit once the default text is already present once per group.
    """
    lines = [f"{default_locale}\t{_clean_catalog_text(default_text, max_text_len)}"]
    for locale, text in locale_texts:
        lines.append(f"{locale}\t{_clean_catalog_text(text, max_text_len)}")
    return "\n".join(lines)


def iter_llm_catalog_batches(
    translations: Dict[TranslationKey, TranslationGroup],
    locales: Sequence[str],
    default_locale: str,
    max_catalog_tokens: Optional[int] = None,
) -> List[str]:
    """Split the catalog into chunks for sequential LLM calls.

    Each translation group becomes one block via :func:`format_catalog_group_block` (default
    text once, then one line per other locale), with blocks separated by a blank line. Blocks
    are kept atomic within a batch -- never split across batches -- so a locale line is never
    separated from the default text it belongs to.

    Batching uses :func:`estimate_llm_tokens` on each block (plus the ``default_locale=`` header
    repeated per batch) so long/CJK-heavy groups consume more of the budget than short ones.
    ``max_catalog_tokens`` caps the estimated tokens for the header + blocks in each batch only;
    keep room in the real prompt for system text, instructions, and output.

    Args:
        max_catalog_tokens: Token budget per batch for catalog content. If ``None``, uses
            :data:`DEFAULT_QUALITY_REVIEW_LLM_MAX_CATALOG_TOKENS`. Per-project overrides live in
            :meth:`SettingsManager.get_quality_review_llm_max_catalog_tokens`.
    """
    budget = max_catalog_tokens
    if budget is None:
        budget = DEFAULT_QUALITY_REVIEW_LLM_MAX_CATALOG_TOKENS
    budget = max(32, int(budget))

    header = f"default_locale={default_locale}\n"
    header_tokens = estimate_llm_tokens(header)

    batches: List[str] = []
    blocks: List[str] = []
    current_tokens = 0

    for group in translations.values():
        default_text = group.get_translation(default_locale) or ""
        locale_texts = [
            (loc, group.get_translation(loc) or "") for loc in locales if loc != default_locale
        ]
        block = format_catalog_group_block(default_locale, default_text, locale_texts) + "\n\n"
        block_tokens = estimate_llm_tokens(block)

        # Oversized block: flush pending blocks, then emit this one alone (individual lines are
        # still truncated by format_catalog_group_block).
        if block_tokens >= budget:
            if blocks:
                batches.append(header + "".join(blocks))
                blocks = []
            batches.append(header + block)
            current_tokens = 0
            continue

        if not blocks:
            blocks = [block]
            current_tokens = header_tokens + block_tokens
            continue

        if current_tokens + block_tokens > budget:
            batches.append(header + "".join(blocks))
            blocks = [block]
            current_tokens = header_tokens + block_tokens
        else:
            blocks.append(block)
            current_tokens += block_tokens

    if blocks:
        batches.append(header + "".join(blocks))
    return batches


def iter_llm_catalog_batches_for_project(
    translations: Dict[TranslationKey, TranslationGroup],
    locales: Sequence[str],
    default_locale: str,
    settings_manager: Optional["SettingsManager"],
    project_path: str,
) -> List[str]:
    """Build LLM catalog batches using per-project token budget from settings (if available)."""
    max_t = DEFAULT_QUALITY_REVIEW_LLM_MAX_CATALOG_TOKENS
    if settings_manager and project_path:
        max_t = settings_manager.get_quality_review_llm_max_catalog_tokens(project_path)
    return iter_llm_catalog_batches(
        translations, locales, default_locale, max_catalog_tokens=max_t
    )

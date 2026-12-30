"""
Batched LLM catalog review.

Each batch is answered with JSON findings (see :mod:`i18n.catalog_review_findings`). The accepted
ones are saved after every batch as a correction list, and in a second one that has all
translations. The report counts them, followed by a
summary that the model writes at the end. The summary has no influence on the findings.
"""

from __future__ import annotations

import datetime
import hashlib
import os
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple, TYPE_CHECKING

from lib.llm import LLMBatchStoppingException, LLMGenerationCancelled
from utils.app_paths import user_data_path
from utils.logging_setup import get_logger
from utils.translations import I18N, _

from .catalog_review_findings import (
    KINDS, RETRY_PROMPT, REVIEW_SYSTEM_PROMPT, SEVERITIES, SUMMARY_SYSTEM_PROMPT, CatalogFinding, build_batches,
    build_review_prompt, build_summary_prompt, check_finding, kind_name, parse_findings, rejection_name,
    severity_name,
)
from .correction_list import catalog_rows, format_rows
from .project_rules import RULES_FILE_NAME, ProjectRules
from .source_excerpts import SourceExcerpts
from .translation_checks import AnswerChecker
from .translation_group import TranslationGroup, TranslationKey
from .translation_quality_review import DEFAULT_QUALITY_REVIEW_LLM_MAX_CATALOG_TOKENS

if TYPE_CHECKING:
    from utils.llm_config import ConfiguredLLM
    from utils.settings_manager import SettingsManager

logger = get_logger("llm_catalog_review")

# The LLM client never logs a response's content (its optional prompt/response history is off by
# default), so a run's answers exist only in memory unless saved here
# -- if the process dies before the run ends (a crash, or the user closing the
# app), that in-memory history is gone. Each response is written to disk immediately as it comes
# in, one markdown file per call, so nothing is lost even if a later call in the same run fails.
REVIEW_LOG_ROOT = Path(user_data_path("llm_review_output"))
CORRECTIONS_FILE = "corrections.tsv"
ALL_TRANSLATIONS_FILE = "all_translations.tsv"
HASHES_FILE = "SHA256SUMS"


class ReviewResponseLog:
    """Saves each prompt/response pair from one catalog review run as its own markdown file
    under :data:`REVIEW_LOG_ROOT`/<run timestamp>/. Best-effort: a logging failure (e.g. a
    read-only filesystem) is reported via ``on_progress`` and otherwise ignored -- it must never
    fail the review itself.
    """

    def __init__(self, on_progress: Optional[Callable[[str], None]] = None) -> None:
        self._n = 0
        self.dir: Optional[Path] = None
        try:
            run_dir = REVIEW_LOG_ROOT / datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
            run_dir.mkdir(parents=True, exist_ok=True)
            self.dir = run_dir
        except OSError as e:
            logger.warning(_("Could not create LLM review log directory: {0}").format(e), exc_info=True)
            if on_progress:
                on_progress(_("Could not create LLM review log directory ({0}).").format(e))

    def write(self, label: str, prompt: str, response: str) -> None:
        if self.dir is None:
            return
        self._n += 1
        slug = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-") or "response"
        path = self.dir / f"{self._n:02d}_{slug}.md"
        try:
            path.write_text(
                f"# {label}\n\n## Prompt\n\n```\n{prompt}\n```\n\n## Response\n\n{response}\n",
                encoding="utf-8",
            )
        except OSError as e:
            logger.warning(_("Could not write LLM review log file {0}: {1}").format(path, e), exc_info=True)


def response_language_name_for_prompts() -> str:
    """Human-readable language name for LLM instructions (follows app locale)."""
    loc = (I18N.locale or "en").lower().split("_")[0]
    names = {
        "en": "English",
        "de": "German",
        "fr": "French",
        "es": "Spanish",
        "it": "Italian",
        "pt": "Portuguese",
        "ja": "Japanese",
        "zh": "Chinese",
        "ko": "Korean",
        "ru": "Russian",
        "pl": "Polish",
    }
    return names.get(loc, loc)


@dataclass
class CatalogLlmReviewResult:
    """Outcome of a full batched catalog LLM review."""

    final_report: str = ""
    error_message: Optional[str] = None
    cancelled: bool = False
    findings: List[CatalogFinding] = field(default_factory=list)
    # Number of findings that were not accepted, by reason (see rejection_name).
    rejected: Counter = field(default_factory=Counter)
    batch_count: int = 0
    reviewed_batches: int = 0
    # Number and reason for each batch without a usable answer.
    failed_batches: List[Tuple[int, str]] = field(default_factory=list)
    # The findings as a correction list, if they were saved.
    corrections_path: Optional[Path] = None
    # All translations reviewed or to be reviewed, with the proposals, if they were saved.
    all_translations_path: Optional[Path] = None

    @property
    def ok(self) -> bool:
        return not self.error_message


def describe_findings(result: CatalogLlmReviewResult) -> str:
    """What was reviewed and found, in numbers. Has no local paths, since it is sent to the LLM."""
    def counts(values, name, order=None):
        found = Counter(values)
        return ", ".join(f"{name(value)}: {found[value]}" for value in order or sorted(found) if found[value])

    lines = [_("Batches reviewed: {0} of {1}").format(result.reviewed_batches, result.batch_count)]
    lines.extend(
        _("Batch {0} was not reviewed: {1}").format(number, reason) for number, reason in result.failed_batches
    )
    lines.append(_("Proposals: {0}").format(len(result.findings)))
    if result.findings:
        lines.append("  " + counts((f.severity for f in result.findings), severity_name, SEVERITIES))
        lines.append("  " + counts((f.kind for f in result.findings), kind_name, tuple(KINDS)))
        lines.append("  " + counts((f.locale for f in result.findings), str))
    if result.rejected:
        lines.append(_("Discarded: {0}").format(sum(result.rejected.values())))
        lines.append("  " + counts(result.rejected.elements(), rejection_name))
    return "\n".join(lines)


def _summarize(
    llm: "ConfiguredLLM", result: CatalogLlmReviewResult, response_language: str, max_tokens: int,
    review_log: Optional[ReviewResponseLog],
) -> str:
    """The model's summary, or a note that there is none. Raises only LLMGenerationCancelled."""
    prompt, included = build_summary_prompt(
        result.findings, describe_findings(result), response_language, max_tokens
    )
    try:
        summary = _llm_generate(llm, prompt, system_prompt=SUMMARY_SYSTEM_PROMPT)
    except LLMGenerationCancelled:
        raise
    except Exception as e:
        logger.warning(_("Final summary LLM failed: {0}").format(e), exc_info=True)
        return _("The summary failed; the proposals are not affected. {0}").format(e)
    if review_log:
        review_log.write("summary", prompt, summary)
    if not summary:
        return _("The model returned an empty summary; the proposals are not affected.")
    if included < len(result.findings):
        summary += "\n\n" + _("The summary is based on the {0} most severe of {1} proposals.").format(
            included, len(result.findings)
        )
    return summary


def _llm_generate(
    llm: "ConfiguredLLM",
    user_prompt: str,
    *,
    system_prompt: Optional[str] = None,
    timeout: int = 2000,
) -> str:
    """Blocking LLM call; returns the answer with any reasoning removed."""
    return (llm.generate_text(user_prompt, system_prompt=system_prompt, timeout=timeout) or "").strip()


def _save_hashes(
    review_log: ReviewResponseLog, project_path: str, translation_files: Sequence[str],
    on_progress: Callable[[str], None],
) -> None:
    """Write the SHA-256 of the translation files and the rules file, which the review is based on.

    The format is that of ``sha256sum``, with paths relative to the project. If a file cannot be
    read, that is reported and nothing is written, since an incomplete list would look complete.
    """
    if review_log.dir is None or not translation_files:
        return
    rules_file = os.path.join(project_path, RULES_FILE_NAME)
    paths = {os.path.abspath(path) for path in translation_files}
    if os.path.isfile(rules_file):
        paths.add(os.path.abspath(rules_file))
    try:
        lines = [
            f"{hashlib.sha256(Path(path).read_bytes()).hexdigest()} *"
            f"{Path(os.path.relpath(path, project_path)).as_posix()}\n"
            for path in sorted(paths)
        ]
        (review_log.dir / HASHES_FILE).write_bytes("".join(lines).encode("utf-8"))
    except (OSError, ValueError) as e:
        message = _("Could not save the hashes of the reviewed files: {0}").format(e)
        logger.warning(message)
        on_progress(message)


def _save_rows(
    review_log: ReviewResponseLog, file_name: str, rows: Iterable[Mapping[str, str]],
    on_progress: Callable[[str], None],
) -> Optional[Path]:
    """Write a correction list; a failure is reported and does not end the review."""
    if review_log.dir is None:
        return None
    path = review_log.dir / file_name
    try:
        path.write_bytes(format_rows(rows).encode("utf-8"))
    except (OSError, UnicodeEncodeError) as e:
        message = _("Could not save the proposals to {0}: {1}").format(path, e)
        logger.error(message)
        on_progress(message)
        return None
    return path


def _with_proposals(
    rows: Iterable[Mapping[str, str]], findings: Sequence[CatalogFinding]
) -> List[Mapping[str, str]]:
    """The rows of the whole catalog, those with a finding replaced by its row."""
    def target(row):
        return row["locale"], row["msgctxt"], row["msgid"]

    proposals = {target(row): row for row in (finding.to_row() for finding in findings)}
    return [{**row, **proposals.get(target(row), {})} for row in rows]


def _ask_for_findings(
    llm: "ConfiguredLLM", prompt: str, label: str, review_log: Optional[ReviewResponseLog],
    should_cancel: Callable[[], bool],
) -> Optional[list]:
    """The unchecked findings; None if a second answer has no valid JSON either."""
    for attempt in range(2):
        if attempt:
            if should_cancel():
                raise LLMGenerationCancelled()
            prompt, label = f"{prompt}\n\n{RETRY_PROMPT}", f"{label}-retry"
        answer = _llm_generate(llm, prompt, system_prompt=REVIEW_SYSTEM_PROMPT)
        if review_log:
            review_log.write(label, prompt, answer)
        records = parse_findings(answer)
        if records is not None:
            return records
    return None


def create_checker(
    translations: Dict[TranslationKey, TranslationGroup], default_locale: str,
    settings_manager: Optional["SettingsManager"], project_path: str,
) -> AnswerChecker:
    """The checks for proposals, with the project's rules and exceptions."""
    rules = next((group.project_rules for group in list(translations.values())), ProjectRules())
    ignore_patterns = ()
    if settings_manager and project_path:
        ignore_patterns = tuple(settings_manager.get_quality_review_script_ignore_patterns(project_path))
    return AnswerChecker(default_locale, rules, ignore_patterns)


def run_catalog_llm_review(
    llm: "ConfiguredLLM",
    translations: Dict[TranslationKey, TranslationGroup],
    locales: Sequence[str],
    default_locale: str,
    settings_manager: Optional["SettingsManager"],
    project_path: str,
    *,
    on_progress: Optional[Callable[[str], None]] = None,
    should_cancel: Optional[Callable[[], bool]] = None,
    log_responses: bool = True,
    excerpts: Optional[SourceExcerpts] = None,
    translation_files: Sequence[str] = (),
) -> CatalogLlmReviewResult:
    """Review the catalog in batches.

    A batch without a usable answer is skipped and named in the report. The run ends early when
    it is cancelled or an error would repeat (``LLMBatchStoppingException``); the result then has
    the findings up to there and no summary.

    ``log_responses`` saves each raw prompt/response pair as it arrives (see
    :class:`ReviewResponseLog`), and two correction lists: the findings, and all translations with
    the findings in them; disable for a fake LLM.
    ``excerpts`` adds source code to the prompts. ``translation_files`` are the files that the
    catalog was read from; their hashes are saved with the responses.
    """
    report = on_progress or (lambda _line: None)
    is_cancelled = should_cancel or (lambda: False)
    response_lang = response_language_name_for_prompts()
    checker = create_checker(translations, default_locale, settings_manager, project_path)
    max_tokens = DEFAULT_QUALITY_REVIEW_LLM_MAX_CATALOG_TOKENS
    if settings_manager and project_path:
        max_tokens = settings_manager.get_quality_review_llm_max_catalog_tokens(project_path)

    batches = build_batches(translations, locales, default_locale, max_tokens, checker.rules, excerpts)
    if not batches:
        return CatalogLlmReviewResult(_("No catalog data to send (empty project or batches)."))

    review_log = ReviewResponseLog(on_progress) if log_responses else None
    if review_log and review_log.dir:
        report(_("Saving LLM responses to {0}").format(review_log.dir))

    n = len(batches)
    result = CatalogLlmReviewResult(batch_count=n)
    seen: Set[Tuple[str, str]] = set()
    all_rows: List[Dict[str, str]] = []
    if review_log and review_log.dir:
        _save_hashes(review_log, project_path, translation_files, report)
        # Taken once, so that the texts are those that the model gets.
        all_rows = catalog_rows(translations, [loc for loc in locales if loc != default_locale], default_locale)
        result.all_translations_path = _save_rows(review_log, ALL_TRANSLATIONS_FILE, all_rows, report)

    def finished(error_message=None, cancelled=False, summary=""):
        result.error_message, result.cancelled = error_message, cancelled
        parts = [describe_findings(result)]
        if result.corrections_path:
            parts.append(_(
                "The proposals are also saved as a correction list, which the All Translations window can import:\n{0}"
            ).format(result.corrections_path))
        if result.all_translations_path:
            parts.append(_("A correction list with all translations, for proofreading:\n{0}").format(
                result.all_translations_path
            ))
        if summary:
            parts.append(_("Summary by the model:") + "\n" + summary)
        result.final_report = "\n\n".join(parts)
        return result

    for i, batch in enumerate(batches):
        if is_cancelled():
            return finished(_("Cancelled."), cancelled=True)
        report(_("Batch {0} / {1}: sending to model…").format(i + 1, n))
        # Asked again for each batch, since the server can be changed during the run.
        with_source_code = excerpts is not None and excerpts.is_allowed()
        prompt = build_review_prompt(batch, response_lang, checker.rules, with_source_code)
        try:
            records = _ask_for_findings(
                llm, prompt, f"batch-{i + 1:02d}-findings", review_log, is_cancelled
            )
        except LLMGenerationCancelled:
            return finished(_("Cancelled."), cancelled=True)
        except LLMBatchStoppingException as e:
            logger.error(_("Batch LLM failed: {0}").format(e), exc_info=True)
            return finished(_("Batch {0} failed: {1}").format(i + 1, e))
        except Exception as e:
            logger.error(_("Batch LLM failed: {0}").format(e), exc_info=True)
            result.failed_batches.append((i + 1, str(e)))
            report(_("Batch {0} failed: {1}").format(i + 1, e))
            continue
        if records is None:
            reason = _("no valid JSON in two answers")
            logger.warning(_("Batch {0} was not reviewed: {1}").format(i + 1, reason))
            result.failed_batches.append((i + 1, reason))
            report(_("Batch {0} was not reviewed: {1}").format(i + 1, reason))
            continue

        result.reviewed_batches += 1
        entries = {entry.id: entry for entry in batch}
        found_before = len(result.findings)
        for record in records:
            finding, rejection = check_finding(record, entries, checker, seen)
            if finding:
                result.findings.append(finding)
            else:
                result.rejected[rejection] += 1
                logger.debug(f"Rejected finding ({rejection}): {record}")
        if review_log and len(result.findings) > found_before:
            result.corrections_path = (
                _save_rows(review_log, CORRECTIONS_FILE, (f.to_row() for f in result.findings), report)
                or result.corrections_path
            )
            result.all_translations_path = (
                _save_rows(review_log, ALL_TRANSLATIONS_FILE, _with_proposals(all_rows, result.findings), report)
                or result.all_translations_path
            )

    if not result.reviewed_batches:
        return finished(_("No batch could be reviewed. {0}").format(result.failed_batches[0][1]))
    if not result.findings:
        return finished()
    if is_cancelled():
        return finished(_("Cancelled before final summary."), cancelled=True)
    report(_("Generating final summary…"))
    try:
        summary = _summarize(llm, result, response_lang, max_tokens, review_log)
    except LLMGenerationCancelled:
        return finished(_("Cancelled before final summary."), cancelled=True)
    return finished(summary=summary)

"""Tests for i18n.llm_catalog_review: the saved prompts, responses and proposals of a run, and how
a run deals with invalid answers, errors and cancellation.

See also tests/test_quality_review_window.py, which patches REVIEW_LOG_ROOT for the UI-thread
tests that start a real _CatalogLlmWorker.
"""

import hashlib
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

from i18n import llm_catalog_review
from i18n.catalog_review_findings import RETRY_PROMPT, REVIEW_SYSTEM_PROMPT, SUMMARY_SYSTEM_PROMPT
from i18n.correction_list import read_rows
from i18n.llm_catalog_review import ReviewResponseLog, run_catalog_llm_review
from i18n.source_excerpts import SourceExcerpts
from i18n.translation_group import TranslationGroup
from lib.llm import LLMBatchStoppingException, LLMGenerationCancelled
from utils.translations import _


@pytest.fixture
def review_log_root():
    """Redirects ReviewResponseLog output to a throwaway temp directory of its own, and
    removes it once the test is done -- whether it passed,
    failed, or raised. TemporaryDirectory's own __exit__ (via the `with` block below) runs on
    generator teardown regardless of outcome, so nothing written during the test survives it.
    """
    with tempfile.TemporaryDirectory(prefix="test_llm_review_output_") as tmp:
        root = Path(tmp) / "llm_review_output"
        with patch.object(llm_catalog_review, "REVIEW_LOG_ROOT", root):
            yield root


def _make_group(msgid: str, values: dict, default_locale: str = "en") -> TranslationGroup:
    g = TranslationGroup(msgid, is_in_base=True)
    g.default_locale = default_locale
    for locale, text in values.items():
        g.add_translation(locale, text)
    return g


class TestReviewResponseLog:
    def test_write_creates_a_markdown_file_with_prompt_and_response(self, review_log_root):
        log = ReviewResponseLog()
        assert log.dir is not None
        assert log.dir.parent == review_log_root

        log.write("batch-01-findings", "the prompt text", "the response text")

        files = list(log.dir.iterdir())
        assert len(files) == 1
        assert files[0].name == "01_batch-01-findings.md"
        content = files[0].read_text(encoding="utf-8")
        assert "the prompt text" in content
        assert "the response text" in content

    def test_successive_writes_are_numbered_in_call_order(self, review_log_root):
        log = ReviewResponseLog()
        log.write("first", "p1", "r1")
        log.write("second", "p2", "r2")

        names = sorted(p.name for p in log.dir.iterdir())
        assert names == ["01_first.md", "02_second.md"]

    def test_label_is_slugified_for_the_filename(self, review_log_root):
        log = ReviewResponseLog()
        log.write("Batch 1 / Findings!!", "p", "r")

        names = [p.name for p in log.dir.iterdir()]
        assert names == ["01_batch-1-findings.md"]


def _finding(number, proposed="Guten Tag", **changes):
    return {
        "id": f"e{number}", "locale": "de", "kind": "style", "severity": "low", "current": f"Hallo {number}",
        "proposed": f"{proposed} {number}", "reason": "Because.", **changes,
    }


def _answer(*findings):
    return json.dumps({"findings": findings})


class _ReviewLlm:
    """Answers the review requests in turn, then the one for the summary; an exception is raised."""

    def __init__(self, *answers, summary="the summary"):
        self.answers = list(answers)
        self.summary = summary
        self.prompts = []
        self.summary_prompts = []

    def generate_text(self, prompt, *, system_prompt=None, timeout=None, priority=None):
        if system_prompt == SUMMARY_SYSTEM_PROMPT:
            self.summary_prompts.append(prompt)
            answer = self.summary
        else:
            assert system_prompt == REVIEW_SYSTEM_PROMPT
            self.prompts.append(prompt)
            answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def _review(llm, batch_count=1, **kwargs):
    """Review a catalog with one entry per batch."""
    groups = [_make_group(f"Hello {i}", {"de": f"Hallo {i}"}) for i in range(1, batch_count + 1)]
    with patch.object(llm_catalog_review, "DEFAULT_QUALITY_REVIEW_LLM_MAX_CATALOG_TOKENS", 1):
        return run_catalog_llm_review(
            llm, {g.key: g for g in groups}, ["en", "de"], "en", settings_manager=None, project_path="", **kwargs
        )


class TestRunCatalogLlmReview:
    def test_findings_are_saved_as_a_correction_list(self, review_log_root):
        result = _review(_ReviewLlm(_answer(_finding(1), _finding(9))))

        assert result.ok
        assert result.rejected == {"unknown_entry": 1}
        rows, errors = read_rows(result.corrections_path.read_bytes())
        assert errors == []
        assert [(r["locale"], r["msgid"], r["current"], r["proposed"], r["severity"]) for r in rows] == [
            ("de", "Hello 1", "Hallo 1", "Guten Tag 1", "low")
        ]
        assert str(result.corrections_path) in result.final_report
        assert _("Proposals: {0}").format(1) in result.final_report
        run_dir, = review_log_root.iterdir()
        assert sorted(p.name for p in run_dir.iterdir()) == [
            "01_batch-01-findings.md", "02_summary.md", "all_translations.tsv", "corrections.tsv",
        ]

    def test_all_translations_are_saved_with_the_proposals(self, review_log_root):
        result = _review(_ReviewLlm(_answer(), _answer(_finding(2)), _answer()), 3)
        rows, errors = read_rows(result.all_translations_path.read_bytes())
        assert errors == []
        assert [(r["locale"], r["msgid"], r["current"], r["proposed"]) for r in rows] == [
            ("de", "Hello 1", "Hallo 1", ""),
            ("de", "Hello 2", "Hallo 2", "Guten Tag 2"),
            ("de", "Hello 3", "Hallo 3", ""),
        ]
        assert str(result.all_translations_path) in result.final_report

    def test_all_translations_are_saved_without_findings_too(self, review_log_root):
        for llm in (_ReviewLlm(_answer()), _ReviewLlm(LLMBatchStoppingException("limit"))):
            rows, _errors = read_rows(_review(llm).all_translations_path.read_bytes())
            assert [row["msgid"] for row in rows] == ["Hello 1"]

    def test_invalid_answer_is_requested_once_more(self, review_log_root):
        llm = _ReviewLlm("no JSON", _answer(_finding(1)))
        result = _review(llm)
        assert len(result.findings) == 1 and result.failed_batches == []
        assert len(llm.prompts) == 2 and RETRY_PROMPT in llm.prompts[1]

    def test_batch_without_usable_answer_is_named_and_the_others_reviewed(self, review_log_root):
        llm = _ReviewLlm(_answer(_finding(1)), "no", "no", ValueError("timeout"), _answer(_finding(4)))
        result = _review(llm, 4)
        assert result.ok
        assert [f.key.msgid for f in result.findings] == ["Hello 1", "Hello 4"]
        assert [number for number, _reason in result.failed_batches] == [2, 3]
        assert _("Batches reviewed: {0} of {1}").format(2, 4) in result.final_report
        assert _("Batch {0} was not reviewed: {1}").format(3, "timeout") in result.final_report

    def test_batch_stopping_error_keeps_the_findings(self, review_log_root):
        llm = _ReviewLlm(_answer(_finding(1)), LLMBatchStoppingException("limit"))
        result = _review(llm, 3)
        assert not result.ok and "limit" in result.error_message
        assert len(result.findings) == 1 and result.corrections_path.exists()
        assert len(llm.prompts) == 2

    def test_cancelling_keeps_the_findings(self, review_log_root):
        llm = _ReviewLlm(*(_answer(_finding(i)) for i in range(1, 11)))
        result = _review(llm, 10, should_cancel=lambda: len(llm.prompts) == 3)
        assert result.cancelled
        assert len(result.findings) == 3
        rows, _errors = read_rows(result.corrections_path.read_bytes())
        assert len(rows) == 3

    def test_no_batch_reviewed_is_an_error(self, review_log_root):
        result = _review(_ReviewLlm("no", "no"))
        assert not result.ok and result.corrections_path is None

    def test_one_request_per_batch(self, review_log_root):
        llm = _ReviewLlm(_answer(), _answer(_finding(2)), _answer())
        assert _review(llm, 3).ok
        assert len(llm.prompts) == 3 and len(llm.summary_prompts) == 1

    def test_summary_gets_the_most_severe_findings_and_no_local_path(self, review_log_root):
        llm = _ReviewLlm(_answer(_finding(1)), _answer(_finding(2, severity="high")))
        result = _review(llm, 2)
        prompt, = llm.summary_prompts
        # The budget of the test has room for one finding.
        assert "Hallo 2" in prompt and "Hallo 1" not in prompt
        assert str(review_log_root) not in prompt and str(result.corrections_path) in result.final_report
        assert "the summary" in result.final_report
        assert _("The summary is based on the {0} most severe of {1} proposals.").format(1, 2) in result.final_report

    @pytest.mark.parametrize("summary", [ValueError("timeout"), LLMBatchStoppingException("limit"), ""])
    def test_failed_summary_does_not_affect_the_findings(self, review_log_root, summary):
        result = _review(_ReviewLlm(_answer(_finding(1)), summary=summary))
        assert result.ok and len(result.findings) == 1
        rows, errors = read_rows(result.corrections_path.read_bytes())
        assert len(rows) == 1 and errors == []
        assert _("Proposals: {0}").format(1) in result.final_report

    def test_no_summary_without_findings_or_after_cancelling(self, review_log_root):
        llm = _ReviewLlm(_answer())
        assert _review(llm).ok and llm.summary_prompts == []

        llm = _ReviewLlm(_answer(_finding(1)))
        result = _review(llm, should_cancel=lambda: bool(llm.prompts))
        assert result.cancelled and len(result.findings) == 1 and llm.summary_prompts == []

        result = _review(_ReviewLlm(_answer(_finding(1)), summary=LLMGenerationCancelled()))
        assert result.cancelled and len(result.findings) == 1

    def test_source_code_is_left_out_once_it_is_not_allowed(self, review_log_root, tmp_path):
        (tmp_path / "app.py").write_text("label = _('Hello 1')\n", encoding="utf-8")
        group = _make_group("Hello 1", {"de": "Hallo 1"})
        group.occurrences = [("app.py", "1")]
        for allowed, sent in (([True, True], True), ([True, False], False)):
            llm = _ReviewLlm(_answer())
            excerpts = SourceExcerpts(str(tmp_path), lambda allowed=allowed: allowed.pop(0))
            run_catalog_llm_review(
                llm, {group.key: group}, ["de"], "en", settings_manager=None, project_path="", excerpts=excerpts
            )
            assert ("label =" in llm.prompts[0]) is sent

    def test_hashes_of_the_reviewed_files_are_saved(self, review_log_root, tmp_path):
        po_file = tmp_path / "locale" / "de" / "base.po"
        po_file.parent.mkdir(parents=True)
        po_file.write_bytes(b"content\r\n")
        (tmp_path / "i18n-rules.toml").write_bytes(b"")
        group = _make_group("Hello 1", {"de": "Hallo 1"})

        def review(*files):
            progress = []
            result = run_catalog_llm_review(
                _ReviewLlm(_answer()), {group.key: group}, ["de"], "en", settings_manager=None,
                project_path=str(tmp_path), translation_files=[str(file) for file in files],
                on_progress=progress.append,
            )
            assert result.ok
            return result.all_translations_path.parent / "SHA256SUMS", progress

        hashes, _progress = review(po_file)
        assert hashes.read_bytes().decode("utf-8").splitlines() == [
            f"{hashlib.sha256(b'').hexdigest()} *i18n-rules.toml",
            f"{hashlib.sha256(po_file.read_bytes()).hexdigest()} *locale/de/base.po",
        ]
        # The folder is named by the second, so the next review can have the same one.
        hashes.unlink()
        hashes, progress = review(po_file, tmp_path / "missing.po")
        assert not hashes.exists()
        assert any("missing.po" in line for line in progress)

    def test_log_responses_false_creates_no_directory(self, review_log_root):
        result = _review(_ReviewLlm(_answer(_finding(1))), log_responses=False)
        assert len(result.findings) == 1 and result.corrections_path is None
        assert result.all_translations_path is None
        assert not review_log_root.exists()

    def test_no_batches_creates_no_directory(self, review_log_root):
        llm = _ReviewLlm()
        assert _review(llm, 0).ok
        assert not llm.prompts
        assert not review_log_root.exists()

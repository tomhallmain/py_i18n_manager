"""Tests for what a catalog review sends to the LLM and for the check of its findings."""

import json

import pytest

from i18n.catalog_review_findings import (
    REVIEW_SYSTEM_PROMPT, build_batches, build_review_prompt, check_finding, format_entry, parse_findings,
)
from i18n.project_rules import ProjectRules, Style, Term
from i18n.source_excerpts import SourceExcerpts
from i18n.translation_checks import AnswerChecker
from i18n.translation_group import TranslationGroup


def _group(msgid, values, **kwargs):
    group = TranslationGroup(msgid, **{"is_in_base": True, **kwargs})
    group.default_locale = "en"
    for locale, text in values.items():
        group.add_translation(locale, text)
    return group


def _batches(*groups, max_tokens=10000, locales=("en", "de", "fr"), **kwargs):
    return build_batches({group.key: group for group in groups}, locales, "en", max_tokens, **kwargs)


class TestBatches:
    def test_texts_are_sent_whole_and_escaped(self):
        source, text = "Line 1\n\t" + "x" * 600, "Zeile \"1\"\nC:\\new"
        (entry,), = _batches(_group("k", {"en": source, "de": text}))
        lines = format_entry(entry).split("\n")
        assert lines == [
            "[e1]", "Translation key: k", f"Source text (en): {json.dumps(source)}", f"de: {json.dumps(text)}"
        ]

    def test_only_what_can_be_corrected_is_sent(self):
        batches = _batches(
            _group("Untranslated", {"de": ""}),
            _group("Stale", {"de": "Alt"}, is_in_base=False),
            _group("days", {"en": ["Mon"], "de": ["Mo"], "fr": "lun."}),
            _group("Open", {"de": "Offen", "fr": " "}),
        )
        assert [(e.key.msgid, dict(e.texts)) for batch in batches for e in batch] == [
            ("days", {"fr": "lun."}), ("Open", {"de": "Offen"}),
        ]
        assert _batches() == []

    def test_entries_are_split_by_budget_with_unique_ids(self):
        groups = [_group(f"Source text number {i}", {"de": f"Zieltext Nummer {i}"}) for i in range(5)]
        big = _group("x" * 2000, {"de": "y" * 2000})
        batches = _batches(*groups[:3], big, *groups[3:], max_tokens=40)
        assert len(batches) > 3
        assert [e.id for batch in batches for e in batch] == [f"e{i}" for i in range(1, 7)]
        assert [len(batch) for batch in batches if batch[0].key == big.key] == [1]

    def test_context_counts_towards_the_budget(self):
        groups = [_group(f"Text {i}", {"de": f"Wort {i}"}) for i in range(2)]
        assert len(_batches(*groups, max_tokens=60)) == 1
        for group in groups:
            group.usage_comment = "comment " * 30
        batches = _batches(*groups, max_tokens=60)
        assert len(batches) == 2
        assert "Translator comment: comment" in format_entry(batches[0][0])


class TestPrompt:
    def test_rules_and_language(self):
        rules = ProjectRules(
            terms=(Term("build", translations={"de": "Build"}),), styles={"de": Style(address="formal")}
        )
        batch, = _batches(
            _group("Building: the build", {"de": "Gebäude"}), _group("Open", {"de": "Offen"}), rules=rules
        )
        prompt = build_review_prompt(batch, "German", rules)
        assert "German" in prompt
        assert prompt.count("formal") == 1
        assert prompt.count('Term "build"') == 1
        assert '"findings"' in REVIEW_SYSTEM_PROMPT and "wrong_meaning" in REVIEW_SYSTEM_PROMPT

    def test_source_code_can_be_left_out(self, tmp_path):
        (tmp_path / "app.py").write_text("label = _('Building')\n", encoding="utf-8")
        group = _group("Building", {"de": "Gebäude"})
        group.occurrences = [("app.py", "1")]
        batch, = _batches(group, excerpts=SourceExcerpts(str(tmp_path), lambda: True))
        assert "label =" in build_review_prompt(batch, "English")
        assert "label =" not in build_review_prompt(batch, "English", with_source_code=False)


class TestFindings:
    def _check(self, seen=None, **changes):
        batch, = _batches(_group("Building: {0}", {"de": "Gebäude\u00a0: {0}"}))
        record = {
            "id": "e1", "locale": "de", "kind": "wrong_meaning", "severity": "high",
            "current": "Gebäude : {0}", "proposed": "Wird gebaut: {0}", "reason": "Not a\nhouse.", **changes,
        }
        return check_finding(record, {e.id: e for e in batch}, AnswerChecker("en"), set() if seen is None else seen)

    def test_accepted_finding_has_the_text_of_the_catalog(self):
        finding, _rejection = self._check()
        row = finding.to_row()
        assert (row["msgid"], row["current"], row["proposed"]) == (
            "Building: {0}", "Gebäude\u00a0: {0}", "Wird gebaut: {0}"
        )
        assert row["severity"] == "high" and row["note"].endswith("Not a house.")

    @pytest.mark.parametrize("changes, rejection", [
        ({"id": "e2"}, "unknown_entry"),
        ({"locale": "fr"}, "unknown_locale"),
        ({"locale": "en"}, "unknown_locale"),
        ({"current": "Haus: {0}"}, "current_differs"),
        ({"proposed": "Gebäude : {0}"}, "unchanged"),
        ({"proposed": "Wird gebaut"}, "check_failed"),
        ({"proposed": " "}, "check_failed"),
        ({"proposed": None}, "malformed"),
        ({"kind": "placeholder"}, "malformed"),
        ({"severity": "5"}, "malformed"),
    ])
    def test_rejected(self, changes, rejection):
        assert self._check(**changes) == (None, rejection)

    def test_small_deviations_in_form_are_accepted(self):
        finding, _rejection = self._check(id="[e1]", kind="Wrong meaning", severity="HIGH", reason=None)
        assert (finding.kind, finding.severity, finding.reason) == ("wrong_meaning", "high", "")

    def test_second_proposal_for_a_translation_is_rejected(self):
        seen = set()
        assert self._check(seen)[0]
        assert self._check(seen, proposed="Bauen: {0}") == (None, "repeated")

    @pytest.mark.parametrize("answer, expected", [
        ('```json\n{"findings": []}\n```', []),
        ('{"findings": [{"id": "e1"}, 5]}', [{"id": "e1"}, 5]),
        ('[{"id": "e1"}]', None),
        ('{"findings": [{"id": "e1"}, {"id"', None),
        ('{"findings": "none"}', None),
        ("No problems.", None),
        ("", None),
    ])
    def test_parse(self, answer, expected):
        assert parse_findings(answer) == expected

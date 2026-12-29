"""Tests for the check of machine translations before they are used."""

from unittest.mock import MagicMock

import pytest

from i18n.project_rules import ProjectRules, whole_text_pattern
from i18n.prompt_context import build_correction_context
from i18n.translation_checks import AnswerChecker
from lib.checked_translation import check_answers
from lib.llm import LLMBatchStoppingException

SOURCE = "Use {0} with --notes."
GOOD = "{0} mit --notes verwenden."
BAD = "Mit --notes verwenden."
WORSE = "Mit --Notizen verwenden."


def _check(answers, ask_again=None):
    checked, stop = check_answers(AnswerChecker("en"), SOURCE, answers, ask_again=ask_again)
    return {loc: (a.text, sorted({e.check_id for e in a.errors})) for loc, a in checked.items()}, stop


def test_good_answers_are_not_requested_again():
    ask_again = MagicMock()
    assert _check({"de": GOOD, "fr": ""}, ask_again) == ({"de": (GOOD, [])}, None)
    ask_again.assert_not_called()


def test_one_more_request_for_the_locales_with_errors():
    ask_again = MagicMock(return_value={"de": GOOD})
    checked, _stop = _check({"de": BAD, "fr": "Utiliser {0} avec --notes."}, ask_again)
    assert checked["de"] == (GOOD, [])
    locales, correction = ask_again.call_args.args
    assert locales == ["de"]
    assert BAD in correction and "placeholders" in correction
    ask_again.assert_called_once()


@pytest.mark.parametrize("second, expected", [
    ({"de": BAD.replace("Mit", "Nur mit")}, BAD.replace("Mit", "Nur mit")),
    ({"de": WORSE}, BAD),
    ({"de": ""}, BAD),
    ({}, BAD),
])
def test_remaining_errors_are_reported_with_the_better_answer(second, expected):
    ask_again = MagicMock(return_value=second)
    checked, _stop = _check({"de": BAD}, ask_again)
    assert checked["de"] == (expected, ["braces", "placeholders"])
    ask_again.assert_called_once()


def test_first_answer_is_kept_if_the_second_request_fails():
    limit = LLMBatchStoppingException("limit")
    assert _check({"de": BAD}, MagicMock(side_effect=limit)) == ({"de": (BAD, ["braces", "placeholders"])}, limit)
    checked, stop = _check({"de": BAD}, MagicMock(side_effect=ValueError("x")))
    assert checked["de"][0] == BAD and stop is None


def test_without_a_second_request_errors_are_still_found():
    assert _check({"de": BAD})[0]["de"][1] == ["braces", "placeholders"]


@pytest.mark.parametrize("source, answer, expected", [
    (" Name: ", "Name:\n", " Name: "),
    ("\n\nDone.\n", "Fertig.", "\n\nFertig.\n"),
    ("\n\nDone.", "  Fertig.", "\n\nFertig."),
    ("\nOne\nTwo\n", "\\nEins\\nZwei\\n", "\nEins\nZwei\n"),
    ("One\nTwo", "Eins\\nZwei\\n", "Eins\nZwei"),
])
def test_whitespace_is_repaired_without_a_second_request(source, answer, expected):
    ask_again = MagicMock()
    checked, _stop = check_answers(AnswerChecker("en"), source, {"de": answer}, ask_again=ask_again)
    assert checked["de"] == (expected, [])
    ask_again.assert_not_called()


def test_missing_inner_newline_is_requested_again():
    ask_again = MagicMock(return_value={"de": "Eins\nZwei"})
    checked, _stop = check_answers(AnswerChecker("en"), "One\nTwo", {"de": "Eins Zwei"}, ask_again=ask_again)
    assert checked["de"] == ("Eins\nZwei", [])
    ask_again.assert_called_once()


def test_checker_uses_rules_ignore_patterns_and_source_locale():
    rules = ProjectRules(protected_patterns=(whole_text_pattern("GitHub"),))
    checker = AnswerChecker("en", rules, (r"\bAPI\b",))
    assert [e.check_id for e in checker.find_errors("On GitHub", "de", "Auf Github")] == ["protected_text"]
    assert checker.find_errors("The API", "ru", "API") == []
    assert checker.find_errors("Sprache: рус", "en", "Language: рус", "de") == []


def test_correction_is_in_english_and_names_unknown_checks():
    text = build_correction_context({"de": ("a", ["newlines", "new_check"])})
    assert text.splitlines()[1] == '- de: "a": its line breaks differ from the source text; new_check'

"""Tests for the LLM request about existing translations at the start of a batch."""

import json

import pytest

from i18n.catalog_survey import MAX_HABITS, MAX_PAIRS_LENGTH, MIN_TRANSLATIONS, CatalogSurvey
from i18n.translation_examples import TranslationExamples
from i18n.translation_group import TranslationGroup

# Enough other translations for the request to be made.
FILLER = {f"Number {word}": f"Nummer {word}" for word in "one two six ten red blue pink gold grey teal".split()}


def _survey(pairs, missing, locale="de", filler=FILLER):
    catalog = {}
    for source, text in {**filler, **pairs}.items():
        group = TranslationGroup(source, is_in_base=True)
        group.add_translation(locale, text)
        catalog[group.key] = group
    return CatalogSurvey(TranslationExamples(catalog, "en"), {locale: missing})


def _run(survey, answer, locale="de"):
    """Run with a fixed answer; returns the prompt."""
    prompts = []

    def generate(prompt):
        prompts.append(prompt)
        return answer if isinstance(answer, str) else json.dumps(answer)

    survey.run(locale, generate)
    return prompts[0]


def test_locale_with_few_translations_is_left_out():
    few = dict(list(FILLER.items())[:MIN_TRANSLATIONS - 1])
    assert _survey({}, ["Open file"], filler=few).locales == []
    assert _survey({}, ["Open file"]).locales == ["de"]


def test_prompt_has_terms_of_missing_and_translated_texts_only():
    survey = _survey({"Asset list": "Asset-Liste", "Branch": "Branch"}, ["Delete assets", "Unknown thing"])
    prompt = _run(survey, {})
    assert 'Terms: ["assets"]' in prompt
    assert '- "Asset list" -> "Asset-Liste"' in prompt
    assert '"Branch"' not in prompt


def test_pairs_that_address_the_user_are_included():
    survey = _survey({"Save your work?": "Möchten Sie speichern?"}, ["Unknown"])
    assert "Möchten Sie speichern?" in _run(survey, {})


def test_prompt_length_is_limited():
    pairs = {f"Asset {'x' * 100} {n:03d} word{'abcdefghij'[n % 10]}": "Asset " + "y" * 150 for n in range(200)}
    missing = [f"asset word{letter}" for letter in "abcdefghij"]
    survey = _survey(pairs, missing)
    assert len(_run(survey, {})) < MAX_PAIRS_LENGTH + 3000


def test_only_translations_found_in_the_catalog_are_accepted():
    survey = _survey({"Asset list": "Asset-Liste", "Open file": "Datei öffnen"}, ["Delete asset file"])
    _run(survey, {"terms": {"asset": ["Vermögenswert"], "file": ["Datei"], "invented": ["Nummer"]}})
    text = survey.text_for("Delete asset file", ["de"])
    assert '"file" -> "Datei"' in text
    assert "asset" not in text and "invented" not in text


def test_most_used_translation_wins_and_others_are_reported():
    survey = _survey(
        {"Asset list": "Asset-Liste", "New asset": "Neues Asset", "Open asset": "Datei öffnen"}, ["Delete asset"]
    )
    _run(survey, {"terms": {"asset": ["Datei", "Asset"]}})
    assert '"asset" -> "Asset"' in survey.text_for("Delete asset", ["de"])
    assert "Datei" in survey.report()


def test_inflected_form_is_not_an_alternative():
    survey = _survey({"Open file": "Datei öffnen", "All files": "Alle Dateien"}, ["Delete file"])
    _run(survey, {"terms": {"file": ["Datei", "Dateien"]}})
    assert survey.results["de"].terms[next(iter(survey.results["de"].terms))].alternatives == ()


def test_compounds_of_the_same_word_are_not_alternatives():
    survey = _survey(
        {"All translations": "Alle Übersetzungen", "Translation error": "Übersetzungsfehler",
         "New translation": "Neue Übertragung"},
        ["Delete translation"],
    )
    _run(survey, {"terms": {"translation": ["Übersetzungen", "Übersetzungsfehler", "Übertragung"]}})
    (term,) = survey.results["de"].terms.values()
    assert (term.translation, term.alternatives) == ("Übersetzungen", ("Übertragung",))


def test_criticism_of_the_catalog_is_not_sent_as_a_rule():
    survey = _survey({}, ["Unknown"])
    _run(survey, {"habits": ["Spelling and wording are inconsistent.", "Tool names are consistently kept."]})
    assert survey.results["de"].habits == ["Tool names are consistently kept."]


def test_short_translation_has_to_be_at_a_word_boundary():
    survey = _survey({"Open file": "Datei anzeigen"}, ["Delete file"])
    _run(survey, {"terms": {"file": "ze"}})
    assert survey.results["de"].terms == {}


def test_only_terms_of_the_text_are_added():
    survey = _survey({"Asset list": "Asset-Liste", "Open file": "Datei öffnen"}, ["Delete asset", "Delete file"])
    _run(survey, {"terms": {"asset": ["Asset"], "file": ["Datei"]}, "address": "Formal", "habits": ["Infinitive."]})
    text = survey.text_for("Delete all files", ["de", "fr"])
    assert "Datei" in text and "Asset" not in text
    assert "- Form of address: formal" in text and "- Infinitive." in text


@pytest.mark.parametrize("address", ["mixed", "unclear", "very polite", None, 5, ["formal"]])
def test_no_rule_without_a_clear_form_of_address(address):
    survey = _survey({}, ["Unknown"])
    _run(survey, {"address": address})
    assert survey.text_for("Unknown", ["de"]) == ""


@pytest.mark.parametrize("answer", [{"terms": ["x"], "habits": {"a": 1}}, {"terms": {"asset": {"a": 1}}, "habits": 3}, {}])
def test_answer_with_wrong_types_is_harmless(answer):
    survey = _survey({"Asset list": "Asset-Liste"}, ["Delete asset"])
    _run(survey, answer)
    assert survey.text_for("Delete asset", ["de"]) == ""


def test_habits_are_limited():
    survey = _survey({}, ["Unknown"])
    _run(survey, {"habits": ["x" * 500, *(f"Habit {n}." for n in range(9))]})
    assert survey.results["de"].habits == [f"Habit {n}." for n in range(MAX_HABITS)]


def test_answer_without_json_raises_and_leaves_no_result():
    survey = _survey({}, ["Unknown"])
    with pytest.raises(ValueError):
        _run(survey, "Sorry, no.")
    assert survey.text_for("Unknown", ["de"]) == ""
    assert survey.report() == ""

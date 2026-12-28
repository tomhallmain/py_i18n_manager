"""Tests for the choice of existing translations sent as examples to the LLM."""

import pytest

from i18n.translation_examples import (
    EXAMPLES_LABEL,
    MAX_EXAMPLES,
    MAX_EXAMPLES_MULTI_LOCALE,
    TranslationExamples,
    significant_words,
)
from i18n.translation_group import TranslationGroup


def _group(msgid, is_in_base=True, context=None, **values):
    group = TranslationGroup(msgid, is_in_base=is_in_base, context=context)
    for locale, text in values.items():
        group.add_translation(locale, text)
    return group


def _lines(groups, text, locales=("de",), key=None):
    examples = TranslationExamples({g.key: g for g in groups}, "en")
    result = examples.text_for(key, text, list(locales))
    if not result:
        return []
    label, *lines = result.split("\n")
    assert label == EXAMPLES_LABEL
    return lines


@pytest.mark.parametrize(
    "forms",
    [
        ("setting", "settings"),
        ("delete", "deletes", "deleted", "deleting"),
        ("entry", "entries"),
        ("branch", "branches"),
        ("process", "processes"),
        ("stop", "stopped"),
    ],
)
def test_inflected_forms_count_as_one_word(forms):
    assert len({significant_words(form) for form in forms}) == 1


def test_placeholders_markup_and_stop_words_are_not_significant():
    assert significant_words("the {name} of %(count)s <b>is</b> %{value} %s") == frozenset()


def test_text_sharing_a_rare_word_comes_first():
    groups = [_group(f"Open file {word}", de=f"Datei {word} öffnen") for word in ("one", "two", "three")]
    groups.append(_group("Asset list", de="Asset-Liste"))
    assert _lines(groups, "Open asset")[0] == '- "Asset list" -> de: "Asset-Liste"'


def test_words_not_covered_yet_get_an_example():
    groups = [_group(f"Export report number {n}", de=f"Bericht {n} exportieren") for n in "abcdefg"]
    groups.append(_group("Long unrelated words around one branch", de="Ein Branch"))
    lines = _lines(groups, "Export report branch")
    assert len(lines) == MAX_EXAMPLES
    assert any("Ein Branch" in line for line in lines)


def test_nothing_similar_gives_no_block():
    assert _lines([_group("Open file", de="Datei öffnen")], "Cancel") == []
    assert _lines([_group("Is it?", de="Ist es?")], "Is it?") == []


def test_own_entry_is_not_an_example():
    group = _group("Open file", de="Datei öffnen")
    assert _lines([group], "Open file", key=group.key) == []


@pytest.mark.parametrize(
    "group",
    [
        _group("Open file {0}", de="Datei öffnen"),
        _group("Open file", de=""),
        _group("Open file"),
        _group("Open file", de="Open file"),
        _group("Open file", is_in_base=False, de="Datei öffnen"),
        _group("Open file " + "x" * 300, de="Datei öffnen"),
    ],
    ids=["placeholder lost", "empty", "missing", "untranslated copy", "stale", "too long"],
)
def test_unusable_entries_are_left_out(group):
    assert _lines([group], "Open file now") == []


def test_unchanged_single_word_is_an_example():
    assert _lines([_group("Asset", de="Asset")], "Delete asset") == ['- "Asset" -> de: "Asset"']


def test_error_in_one_locale_leaves_the_others_usable():
    group = _group("Open file {0}", de="Datei öffnen", fr="Ouvrir {0}")
    assert _lines([group], "Open file", ["de", "fr"]) == ['- "Open file {0}" -> fr: "Ouvrir {0}"']


def test_several_locales_share_fewer_examples():
    groups = [_group(f"Open file {n}", de=f"Datei {n}", fr=f"Fichier {n}", es="x") for n in "abcdefg"]
    lines = _lines(groups, "Open file", ["de", "fr"])
    assert len(lines) == MAX_EXAMPLES_MULTI_LOCALE
    assert lines[0] == '- "Open file a" -> de: "Datei a", fr: "Fichier a"'


def test_message_context_and_line_breaks_are_shown():
    group = _group("Open\nfile", context="menu", de="Datei\nöffnen")
    assert _lines([group], "Open") == ['- "Open\\nfile" (message context: menu) -> de: "Datei\\nöffnen"']


def test_key_based_entries_use_the_default_locale_text():
    group = _group("views.home.title", en="Open file", de="Datei öffnen")
    assert _lines([group], "Open file now") == ['- "Open file" -> de: "Datei öffnen"']


def test_closeness_in_meaning_adds_to_shared_words():
    groups = [
        _group("Application name", de="Name"), _group("Use the application", de="Verwenden"),
        _group("Accept changes", de="Annehmen"), _group("Red", de="Rot"),
    ]
    meaning = {"Use the application": 0.8, "Accept changes": 0.9, "Application name": 0.1, "Red": 0.0}
    examples = TranslationExamples(
        {g.key: g for g in groups}, "en", closeness=lambda text, others: [meaning[other] for other in others]
    )
    lines = examples.text_for(None, "Confirm application", ["de"]).split("\n")[1:]
    assert [line.split('"')[1] for line in lines] == [
        "Use the application", "Accept changes", "Application name", "Red"
    ]


def test_later_catalog_changes_are_not_seen():
    group = _group("Open file", de="Datei öffnen")
    catalog = {group.key: group}
    examples = TranslationExamples(catalog, "en")
    group.add_translation("de", "geändert")
    catalog.clear()
    assert "Datei öffnen" in examples.text_for(None, "Open file", ["de"])

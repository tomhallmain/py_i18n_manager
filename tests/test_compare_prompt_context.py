"""Tests for the measures and the review file of scripts/compare_prompt_context.py."""

import json
import random

import pytest

from i18n.translation_group import TranslationGroup
from scripts import compare_prompt_context as script


def _catalog(pairs, locale="de"):
    catalog = {}
    for source, text in pairs.items():
        group = TranslationGroup(source, is_in_base=True)
        group.add_translation(locale, text)
        catalog[group.key] = group
    return catalog


def _text(number, answers, reference="Datei", expected=("datei",), locale="de"):
    return {
        "id": number, "locale": locale, "source": f"File {number}", "reference": reference, "used_in": "",
        "expected_terms": list(expected), "contexts": {variant: "" for variant in answers},
        "answers": {v: [{"text": a, "seconds": 1.0, "error": False}] for v, a in answers.items()},
    }


def test_only_correct_translations_serve_as_reference():
    catalog = _catalog({"Open file": "Datei", "Open {0}": "ohne", "Close": "Close", "Save it": ""})
    keys = script.translated_keys(catalog, "en", "de")
    assert [key.msgid for key in keys] == ["Open file"]


def test_held_out_translations_are_removed_from_a_copy():
    catalog = _catalog({"Open file": "Datei \u00f6ffnen", "open file": "datei \u00f6ffnen", "Save": "Speichern"})
    key = next(iter(catalog))
    result = script.without_translations(catalog, [key], "en", ["de"])
    assert [group.values.get("de") for group in result.values()] == [None, None, "Speichern"]
    assert catalog[key].values["de"] == "Datei \u00f6ffnen"


def test_texts_from_a_file(tmp_path):
    catalog = _catalog({"Open file": "x", "Two\nlines": "y"})
    path = tmp_path / "texts.txt"
    path.write_text("Two\\nlines\n\nUnknown\nOpen file\n", encoding="utf-8")
    keys, unknown = script.keys_from_file(path, catalog, "en")
    assert [key.msgid for key in keys] == ["Two\nlines", "Open file"]
    assert unknown == ["Unknown"]


def test_established_terms_come_from_words_that_occur_together():
    pairs = [("Open file", "Datei \u00f6ffnen"), ("Delete files", "Dateien l\u00f6schen"),
             ("New file", "Neue Datei"), ("Open branch", "Branch \u00f6ffnen")]
    terms = script.established_terms(pairs)
    assert list(terms.values()) == ["datei"]
    assert script.expected_terms("Copy file", "Datei kopieren", terms)
    assert script.expected_terms("Copy file", "Akte kopieren", terms) == []


@pytest.mark.parametrize("text, term, expected", [
    ("Alle Dateien", "datei", True),
    ("\u00dcbersetzungsdateien", "datei", True),
    ("Projektverzeichnis", "projekt", True),
    ("Projektanalyseergebnisse", "analyse", True),
    ("GSM-Server", "gsm", True),
    ("mit ung\u00fcltigem Zeichensatz", "ung\u00fcltige", True),
    ("Vorlage erstellen", "erstellt", True),
    ("nachdem", "nach", False),
    ("Daten", "datei", False),
    ("erste", "erstellt", False),
    ("erstellt", "erste", False),
])
def test_terms_are_compared_as_whole_words(text, term, expected):
    assert script.uses_term(text, term) is expected


def test_short_terms_are_established_too():
    pairs = [("LLM server", "GSM-Server"), ("LLM error", "GSM-Fehler"), ("Ask the LLM", "GSM fragen")]
    assert "gsm" in script.established_terms(pairs).values()


def test_embeddings_are_requested_once_per_text():
    requests = []

    def embed(texts):
        requests.append(texts)
        return [{"a": [2, 0], "b": [3, 3], "c": [0, 1]}[text] for text in texts]

    embeddings = script.Embeddings(embed)
    embeddings.add(["a"])
    assert embeddings.closeness("a", ["b", "c", "a"]) == pytest.approx([0.5 ** 0.5, 0, 1])
    assert requests == [["a"], ["b", "c"]]


def test_vectors_are_put_in_the_order_of_the_request():
    data = [{"index": 1, "embedding": [2]}, {"index": 0, "embedding": [1]}]
    assert script.vectors_from({"data": data}, 2) == [[1.0], [2.0]]
    for answer in ({"data": data[:1]}, {"error": "x"}, []):
        with pytest.raises(ValueError):
            script.vectors_from(answer, 2)


def test_project_path_is_spelled_as_in_the_settings(tmp_path, monkeypatch):
    stored = f"{tmp_path.as_posix()}/project/"
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"project_settings": {stored: {}}}), encoding="utf-8")
    monkeypatch.setenv("PY_I18N_MANAGER_SETTINGS_PATH", str(settings))
    assert script.stored_project_path(str(tmp_path / "project")) == stored
    other = str(tmp_path / "other")
    assert script.stored_project_path(other) == other


def test_sign_test():
    assert script.sign_test(0, 0) == 1.0
    assert script.sign_test(5, 5) == 1.0
    assert script.sign_test(6, 0) == pytest.approx(0.03125)


def test_summary_compares_with_the_first_variant():
    texts = [_text(n, {"none": "Akte", "examples": "Datei"}) for n in range(1, 7)]
    lines = script.summary(texts, ["none", "examples"]).splitlines()
    assert "0/6 0%" in lines[1]
    assert "6/6 100%" in lines[2]
    assert "examples vs. none: 6 better, 0 worse (p=0.03)" in lines
    assert "  better    1  de +datei" in lines


def test_locales_of_one_text_count_as_one_comparison():
    texts = [
        _text(1, {"none": "Akte", "examples": "Datei"}),
        _text(1, {"none": "dossier", "examples": "fichier"}, "fichier", ("fichier",), "fr"),
    ]
    lines = script.summary(texts, ["none", "examples"]).splitlines()
    assert "examples vs. none: 1 better, 0 worse (p=1.00)" in lines
    assert "  better    1  de +datei; fr +fichier" in lines
    assert "examples    " + f"{'1/1':>14}" * 2 in lines


def test_examples_are_a_second_reference():
    assert script.compared_pairs(["none", "examples", "survey", "embeddings"]) == [
        ("examples", "none"), ("survey", "none"), ("embeddings", "none"),
        ("survey", "examples"), ("embeddings", "examples"),
    ]
    assert script.compared_pairs(["examples", "embeddings"]) == [("embeddings", "examples")]


@pytest.mark.parametrize("delimiter, encoding", [(",", "utf-8-sig"), (";", "cp1252"), ("\t", "utf-8")])
def test_marked_rows_are_counted_per_variant(tmp_path, capsys, delimiter, encoding):
    texts = [_text(1, {"none": "\u00c4kte", "facts": "Datei", "survey": "Datei"})]
    (tmp_path / script.RESULTS_FILE).write_text(
        json.dumps({"variants": ["none", "facts", "survey"], "texts": texts}), encoding="utf-8"
    )
    path = tmp_path / script.REVIEW_FILE
    script.write_review(path, texts, random.Random(1))
    content = path.read_text(encoding="utf-8-sig")
    assert content.count("Datei,Datei") == 1  # equal answers share a row
    content = content.replace("1,de,,File 1,\u00c4kte", "1,de,x,File 1,\u00c4kte").replace(",", delimiter)
    path.write_text(content, encoding=encoding)

    assert script.score(tmp_path) == 0
    output = capsys.readouterr().out
    assert "none           1 of 1 wrong (100%)" in output
    assert "facts          0 of 1 wrong (0%)" in output
    assert "facts vs. none: 1 better, 0 worse (p=1.00)  better: 1" in output


def test_locales_are_listed_or_left_to_the_project():
    assert script.parse_args(["run", "p", "--locale", "de, fr,de"]).locale == ["de", "fr"]
    args = script.parse_args(["run", "p"])
    assert args.locale is None and args.mode is None


def test_variants_are_checked_and_ordered():
    args = script.parse_args(["run", "p", "--locale", "de", "--variants", "survey,none"])
    assert args.variants == ["none", "survey"]
    with pytest.raises(SystemExit):
        script.parse_args(["run", "p", "--locale", "de", "--variants", "all"])

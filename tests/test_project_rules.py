"""Tests for the project rules file, :mod:`i18n.project_rules`."""

import re
from pathlib import Path

import pytest

from i18n.project_rules import ProjectRules, Term, for_locale, load_project_rules, whole_text_pattern

_FULL_FILE = r"""
protected = ["app-release", "GitHub"]
protected_patterns = ['\[[a-z_.]+\]']

[style.de]
address = "Sie"
[style.fr]
space_before_punctuation = "\u00a0"

[[terms]]
source = "asset"
note = "A file of a release"
de = "Asset"
ja = "アセット"
avoid.de = ["Vermögenswert"]

[[rules]]
name = "Menu paths"
source = 'File > '
require = '→'
locales = ["de", "fr"]
"""


@pytest.fixture
def load(tmp_path):
    def _load(text):
        path = tmp_path / "i18n-rules.toml"
        path.write_text(text, encoding="utf-8")
        return load_project_rules(str(path))
    return _load


def test_example_file_is_valid():
    rules = load_project_rules(str(Path(__file__).parent.parent / "i18n-rules.toml.example"))
    assert rules.errors == ()
    assert rules.protected_patterns and rules.terms and rules.styles and rules.custom_rules


def test_without_a_file_there_are_no_rules(tmp_path):
    rules = load_project_rules(str(tmp_path / "i18n-rules.toml"))
    assert (rules.protected_patterns, rules.terms, rules.errors) == ((), (), ())


def test_every_section_is_read(load):
    rules = load(_FULL_FILE)
    assert rules.errors == ()
    assert len(rules.protected_patterns) == 3
    assert rules.styles["de"].address == "Sie"
    assert rules.styles["fr"].space_before_punctuation == "\u00a0"
    term = rules.terms[0]
    assert (term.source, term.translations) == ("asset", {"de": "Asset", "ja": "アセット"})
    assert term.avoid == {"de": ("Vermögenswert",)}
    rule = rules.custom_rules[0]
    assert (rule.name, rule.require.pattern, rule.forbid, rule.locales) == ("Menu paths", "→", None, ("de", "fr"))


@pytest.mark.parametrize("text, place", [
    ("colour = 1", "colour"),
    ("protected = 'GitHub'", "protected"),
    ("protected = ['GitHub', 3]", "protected[2]"),
    ("protected_patterns = ['ok', '[']", "protected_patterns[2]"),
    ("[[terms]]\nde = 'Asset'", "terms[1].source"),
    ("[[terms]]\nsource = 'asset'\nremark = 'x'", "terms[1].remark"),
    ("[[terms]]\nsource = 'asset'\navoid.de = 'x'", "terms[1].avoid.de"),
    ("[style.de]\nadress = 'Sie'", "style.de.adress"),
    ("[style.ja]\npunctuation_width = 'wide'", "style.ja.punctuation_width"),
    ("[[rules]]\nname = 'a'\nsource = 'b'", "rules[1].require"),
])
def test_errors_name_their_place(load, text, place):
    errors = load(text).errors
    assert len(errors) == 1
    assert errors[0].startswith(place + ":")


def test_syntax_error_names_the_line(load):
    errors = load("protected = [").errors
    assert len(errors) == 1
    assert "line" in errors[0] or "end of document" in errors[0]


def test_valid_parts_are_kept(load):
    rules = load("protected = ['GitHub']\nprotected_patterns = ['[']")
    assert [bool(p.search("on GitHub")) for p in rules.protected_patterns] == [True]
    assert len(rules.errors) == 1


def test_language_applies_to_its_regions():
    values = {"de": 1, "de-AT": 2, "zh_Hant": 3}
    assert [for_locale(values, name) for name in ("de", "de_CH", "de_AT", "zh_Hant_TW", "fr")] == [1, 1, 2, 3, None]


def test_term_occurs_as_a_word_or_plural():
    rules = ProjectRules(terms=(Term("asset"),))
    assert rules.terms_in("Upload the Assets") == [Term("asset")]
    assert rules.terms_in("The assetless release") == []


def test_term_within_a_longer_term_or_protected_text_does_not_count():
    rules = ProjectRules(
        protected_patterns=(whole_text_pattern("app-release"),),
        terms=(Term("release"), Term("release notes")),
    )

    def found(text):
        return [term.source for term in rules.terms_in(text)]

    assert found("Edit the release notes") == ["release notes"]
    assert found("Release notes of the release") == ["release", "release notes"]
    assert found("Run app-release with --release") == []


def test_whole_text_pattern():
    assert whole_text_pattern("GitHub").search("на GitHub.")
    assert not whole_text_pattern("GitHub").search("GitHubs")
    assert whole_text_pattern('"linux-x64"').search('x"linux-x64"y')
    assert whole_text_pattern("asset", re.IGNORECASE).search("Asset")

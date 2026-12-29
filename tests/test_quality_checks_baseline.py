"""How the translation checks behave together, and at the edges of the script checks."""

import pytest

from i18n.character_checks import breaks_punctuation_style
from i18n.invalid_character_set import InvalidCharacterSetAnalyzer
from i18n.leading_case import has_leading_case_mismatch
from i18n.project_rules import ProjectRules, Style, whole_text_pattern
from i18n.script_utils import is_latin_char
from i18n.stop_character_utils import (
    normalize_translation_trailing_stop,
    strip_sentence_punct_after_close_paren,
    translation_has_stop_inconsistency_vs_source,
)
from i18n.text_scrub import scrub_dynamic_segments
from i18n.translation_checks import find_problems
from i18n.translation_group import TranslationGroup
from i18n.translation_quality_review import collect_project_quality_findings
from utils.globals import QualityHeuristicKind as Kind

CLEAN = {
    "en": "Save {0} files to --output.",
    "de": "{0} Dateien nach --output speichern.",
    "fr": "Enregistrer {0} fichiers à --output.",
    "ru": "Сохранить {0} файлов в --output.",
    "ja": "{0} 個のファイルを --output に保存します。",
    "ko": "{0}개의 파일을 --output에 저장합니다.",
    "zh": "将 {0} 个文件保存到 --output。",
}


def _group(values):
    group = TranslationGroup(values["en"], is_in_base=True)
    group.default_locale = "en"
    for locale, text in values.items():
        group.add_translation(locale, text)
    return group


def _signals(values):
    group = _group(values)
    findings = collect_project_quality_findings({group.key: group}, list(values), "en").findings
    return [(f.signal, f.locale or f.notes) for f in findings]


# --- All checks on one message ---------------------------------------------------------------


def test_correct_translations_have_no_findings():
    assert find_problems(_group(CLEAN), list(CLEAN)) == []
    assert _signals(CLEAN) == []


@pytest.mark.parametrize("check_id, text", [
    ("missing", ""),
    ("placeholders", "Dateien nach --output speichern."),
    ("braces", "{0 Dateien nach --output speichern."),
    ("protected_text", "{0} Dateien nach --ausgabe speichern."),
    ("outer_spaces", " {0} Dateien nach --output speichern."),
    ("newlines", "{0} Dateien\nnach --output speichern."),
    ("character_set", "Сохранить {0} файлов в --output."),
])
def test_each_error_is_found_in_its_locale_only(check_id, text):
    findings = find_problems(_group({**CLEAN, "de": text}), list(CLEAN))
    assert check_id in {f.check_id for f in findings}
    assert {f.locale for f in findings} == {"de"}


@pytest.mark.parametrize("changed, signal, locales", [
    ({"de": "{0} Dateien nach --ausgabe speichern."}, Kind.PROTECTED_TEXT_CHANGED, "de"),
    ({"de": "{0} Dateien nach --output speichern"}, Kind.STOP_CHARACTER_INCONSISTENCY, "de"),
    ({"de": '"{0}" Dateien nach --output speichern.'}, Kind.QUOTE_STYLE_MISMATCH, "de"),
    ({"fr": "enregistrer {0} fichiers à --output."}, Kind.LEADING_CASE_MISMATCH, "fr"),
    ({"de": CLEAN["en"]}, Kind.IDENTICAL_TO_DEFAULT, "de"),
    ({"de": CLEAN["fr"]}, Kind.IDENTICAL_TO_NONDEFAULT, "de, fr"),
    ({"ru": "Сохранить {0} files в --output."}, Kind.LATIN_IN_CJK_LOCALE, "ru"),
    # The first letter is a Latin C.
    ({"ru": "\u0043охранить {0} файлов в --output."}, Kind.LATIN_MIXED_SCRIPT_IN_NON_LATIN_LOCALE, "ru"),
])
def test_each_heuristic_reports_nothing_else(changed, signal, locales):
    assert _signals({**CLEAN, **changed}) == [(signal, locales)]


def test_heuristics_skip_missing_translations():
    assert _signals({**CLEAN, "de": "", "ru": " "}) == []


# --- Character sets --------------------------------------------------------------------------


@pytest.mark.parametrize("locale, text, invalid", [
    ("ru", "абв ab", False),
    ("ru", "абв abc", True),
    ("de", "abc аб", False),
    ("de", "ab аб", True),
])
def test_character_set_threshold_is_exclusive(locale, text, invalid):
    assert InvalidCharacterSetAnalyzer.analyze_locale(locale, text, 0.4) is invalid


@pytest.mark.parametrize("locale, text", [
    ("ja", "人々の設定"),
    ("ja", "サーバーを「Enter」で開く"),
    ("de", "Dauer: 5 µs"),
    ("es", "1.º intento"),
    ("pt", "2.ª tentativa"),
    ("fr", "Réglages de l’œuvre, ça y est"),
    ("tr", "Işığı kapat"),
    ("vi", "Lưu tất cả tệp"),
    ("sr", "Подешавања"),
    ("zh_Hant", "儲存設定"),
])
def test_correct_characters(locale, text):
    assert not InvalidCharacterSetAnalyzer.analyze_locale(locale, text)


@pytest.mark.parametrize("original, translation", [
    ("Press Ω to reset", "Zum Zurücksetzen Ω drücken"),
    ("Language: 日本語", "Sprache: 日本語"),
    # The words shared with the original count too.
    ("Reset Ω", "Reset Ω"),
    ("Status Ω: {0}", "Status Ω: {0}"),
])
def test_foreign_script_of_the_original_is_accepted(original, translation):
    values = {"en": original, "de": translation}
    assert InvalidCharacterSetAnalyzer.find_invalid_locales(values, default_locale="en") == []


@pytest.mark.parametrize("locale, text", [
    ("ja", "ﾌｧｲﾙ"),
    ("sr_Latn", "Podešavanja"),
    ("uz_Cyrl", "Сақлаш"),
    ("ku", "Mîheng"),
    ("ku", "ڕێکخستن"),
    ("ja", "𠮷野家"),
    ("am", "ሰላም ዓለም"),
    ("dv", "ދިވެހި"),
    ("bo", "བོད་སྐད"),
])
def test_script_of_locale_and_characters(locale, text):
    assert not InvalidCharacterSetAnalyzer.analyze_locale(locale, text)


def test_script_subtag_goes_before_the_language():
    assert InvalidCharacterSetAnalyzer.analyze_locale("sr_Latn", "Подешавања")
    assert InvalidCharacterSetAnalyzer.analyze_locale("sr_Cyrl", "Podešavanja")


@pytest.mark.parametrize("locale, text, original, foreign", [
    ("ko", "파일을 저장하세요.それでも 계속합니다.", "Save the file.", True),
    ("de", "D\u0430tei speichern", "Save file", True),
    ("ru", "Сохранить φайл", "Save file", True),
    ("zh", "保存の文件", "Save file", True),
    ("ru", "Сохранить file", "Save it", False),
    ("de", "Sprache: 日本語", "Language: 日本語", False),
    ("de", "5 \u03bcs, 5 \u00b5s, 1.º, ʼn", "5 us", False),
    ("ja", "人々はｱイう", "People", False),
    ("ja", "\uff8c\uff67\uff72\uff99", "File", False),
    ("ko", "파일", "ファイル", False),
])
def test_foreign_letters(locale, text, original, foreign):
    assert InvalidCharacterSetAnalyzer.has_foreign_letters(locale, text, original) is foreign


@pytest.mark.parametrize("protected, invalid", [((), ["ja"]), (("Python",), [])])
def test_character_set_skips_protected_texts_of_the_rules_file(protected, invalid):
    group = _group({"en": "{0}, Python {1}", "ja": "{0}、Python {1}"})
    group.project_rules = ProjectRules(protected_patterns=tuple(map(whole_text_pattern, protected)))
    assert group.get_invalid_character_set_locales() == invalid


# --- Quotes, hyphens and punctuation ---------------------------------------------------------


@pytest.mark.parametrize("original, translation, check_id, severity", [
    ('Say "x"', 'Sage \\"x\\"', "escaped_quotes", "error"),
    ("Save file", "D\u0430tei speichern", "foreign_letters", "error"),
    ("Save file", "E\u2011Mail speichern", "non_breaking_hyphen", "hint"),
])
def test_errors_and_hints_about_characters(original, translation, check_id, severity):
    group = _group({"en": original, "de": translation})
    findings = find_problems(group, ["en", "de"])
    assert [(f.check_id, f.severity, f.locale) for f in findings] == [(check_id, severity, "de")]
    # Hints are no errors in the statistics.
    assert group.get_other_error_locales() == (["de"] if severity == "error" else [])
    assert find_problems(_group({"en": translation, "de": translation}), ["en", "de"]) == []


def test_changed_hyphen_in_protected_text_is_reported_once():
    group = _group({"en": "Use --no-build", "de": "--no\u2011build verwenden"})
    assert [f.check_id for f in find_problems(group, ["en", "de"])] == ["protected_text"]
    assert _signals({"en": "Use --no-build", "de": "--no\u2011build verwenden"}) == [
        (Kind.PROTECTED_TEXT_CHANGED, "de")
    ]


@pytest.mark.parametrize("style, text, breaks", [
    (Style(), "Nom: x, 名前: x", False),
    (Style(space_before_punctuation="\u00a0"), "Nom\u00a0: {0}", False),
    (Style(space_before_punctuation="\u00a0"), "Vraiment\u00a0?!", False),
    (Style(space_before_punctuation="\u00a0"), "Nom: {0}", True),
    (Style(space_before_punctuation="\u00a0"), "Nom : {0}", True),
    (Style(space_before_punctuation="\u00a0"), "À 10:30, https://x.org, a &amp; b, {0:>5}", False),
    (Style(punctuation_width="full"), "名前：{0}、保存しました。", False),
    (Style(punctuation_width="full"), "名前: {0}", True),
    (Style(punctuation_width="full"), "設定 (推奨)", True),
    (Style(punctuation_width="full"), "読込中... 設定.json LoRA (v2)", False),
    (Style(punctuation_width="half"), "名前: {0}。", False),
    (Style(punctuation_width="half"), "名前：{0}", True),
])
def test_punctuation_style(style, text, breaks):
    assert breaks_punctuation_style(text, style) is breaks


def test_punctuation_style_is_a_hint_for_its_locale():
    group = _group({"en": "Name: {0}", "fr_CA": "Nom: {0}", "de": "Name: {0}"})
    group.project_rules = ProjectRules(styles={"fr": Style(space_before_punctuation="\u00a0")})
    findings = find_problems(group, ["en", "fr_CA", "de"])
    assert [(f.check_id, f.severity, f.locale) for f in findings] == [("punctuation_style", "hint", "fr_CA")]
    findings = collect_project_quality_findings(
        {group.key: group}, ["en", "fr_CA", "de"], "en", rules=group.project_rules
    ).findings
    assert (Kind.PUNCTUATION_STYLE, "fr_CA") in [(f.signal, f.notes) for f in findings]


@pytest.mark.parametrize("ch, expected", [
    ("a", True), ("é", True), ("ß", True), ("ı", True), ("Ａ", True), ("ﬁ", True),
    ("\u0441", False), ("Ω", False), ("あ", False), ("1", False), (".", False), ("ⓐ", False), ("", False),
])
def test_is_latin_char(ch, expected):
    assert is_latin_char(ch) is expected


# --- Case of the first letter ----------------------------------------------------------------


@pytest.mark.parametrize("original, translation, locale", [
    ("Save file", "speichern", "de"),
    ("file", "Fichier", "fr"),
    ("Save", "сохранить", "ru"),
    ("Save?", "¿guardar?", "es"),
    ("<b>Save</b>", "<b>enregistrer</b>", "fr"),
    ("&File", "&fichier", "fr"),
    ("...and more", "…Et plus", "fr"),
])
def test_leading_case_mismatch(original, translation, locale):
    assert has_leading_case_mismatch(original, translation, "en", locale)
    assert not has_leading_case_mismatch(original, original, "en", locale)


@pytest.mark.parametrize("original, translation, locale", [
    ("Save", "Enregistrer", "fr"),
    # German nouns
    ("file", "Datei", "de_AT"),
    # Placeholders, numbers and protected texts at the start
    ("Save {0}", "{0} speichern", "de"),
    ("%{name} files", "Fichiers de %{name}", "fr"),
    ("3 files", "Trois fichiers", "fr"),
    ("Use --notes", "--notes verwenden", "de"),
    # Acronyms and names
    ("API key", "clé API", "fr"),
    ("iPhone sync", "Synchroniser", "fr"),
    ("Python files", "fichiers Python", "fr"),
    ("npm failed", "Échec de npm", "fr"),
    ("Monday", "lunes", "es"),
    # Scripts without capitals at the start
    ("Save", "保存", "ja"),
    ("the Python file", "Pythonファイル", "ja"),
    ("Save", "შენახვა", "ka"),
    ("A file", "'n Lêer", "af"),
    ("", "x", "fr"),
    ("Save", "", "fr"),
])
def test_accepted_leading_case(original, translation, locale):
    assert not has_leading_case_mismatch(original, translation, "en", locale)


def test_leading_case_with_german_as_default_locale():
    assert not has_leading_case_mismatch("Datei", "file", "de", "en")
    assert has_leading_case_mismatch("speichern", "Save", "de", "en")


def test_leading_case_skips_protected_texts_of_the_rules_file():
    patterns = (whole_text_pattern("Mustermeister"),)
    assert has_leading_case_mismatch("Mustermeister help", "aide", "en", "fr")
    assert not has_leading_case_mismatch("Mustermeister help", "aide", "en", "fr", patterns)


# --- Placeholders and markup -----------------------------------------------------------------


@pytest.mark.parametrize("text, expected", [
    ("{0} files", " files"),
    ("a {b {c}} d", "a  d"),
    ("%1$s von %d", " von "),
    ("%(name)s da", " da"),
    ("<b>Fett</b> <br/>x", "Fett x"),
    ("1 < 2 und 3 > 2", "1 < 2 und 3 > 2"),
    ("100 %", "100 %"),
    ("", ""),
    (None, ""),
])
def test_scrub_dynamic_segments(text, expected):
    assert scrub_dynamic_segments(text) == expected


def test_scrub_keeps_the_letter_after_a_ruby_placeholder():
    assert scrub_dynamic_segments("%{name} datei") == " datei"


# --- Trailing punctuation --------------------------------------------------------------------


@pytest.mark.parametrize("source, translation, locale, inconsistent", [
    ("Done", "Fertig", "de", False),
    ("Done. ", "Fertig.", "de", False),
    ("Save!", "Speichern.", "de", True),
    ("Loading...", "Lädt.", "de", True),
    ("Loading...", "Lädt…", "de", False),
    # A no-break space before the mark is kept.
    ("Save?", "Enregistrer\u00a0?", "fr", False),
    ("Done.", "完了。", "ja", False),
    ("Done.", "完了.", "ja", True),
    ("Save?", "保存?", "zh", False),
    ("Save?", "保存！", "zh", True),
    ("Save?", "저장?", "ko", False),
    ("Save?", "حفظ؟", "ar", False),
    ("Save?", "حفظ?", "ar", True),
    ("", "x.", "de", False),
    ("Save.", " ", "de", False),
])
def test_trailing_stop(source, translation, locale, inconsistent):
    assert translation_has_stop_inconsistency_vs_source(source, translation, locale) is inconsistent


@pytest.mark.parametrize("source, translation, locale, expected", [
    ("Save?", "Enregistrer\u00a0?", "fr", "Enregistrer\u00a0?"),
    ("Done.", "完了", "ja", "完了。"),
    ("Done", "Fertig!", "de", "Fertig"),
    ("Loading...", "Lädt…", "de", "Lädt..."),
    ("Done.", None, "de", ""),
])
def test_normalized_trailing_stop(source, translation, locale, expected):
    assert normalize_translation_trailing_stop(source, translation, locale) == expected


@pytest.mark.parametrize("text, expected", [
    ("(x).", "(x)"), ("(x)...", "(x)"), ("（x）。", "（x）"), ("x.", "x."),
])
def test_stop_after_closing_parenthesis(text, expected):
    assert strip_sentence_punct_after_close_paren(text) == expected

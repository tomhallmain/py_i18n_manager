"""Tests for :func:`i18n.translation_checks.find_problems`."""

from i18n.translation_checks import SEVERITY_ERROR, SEVERITY_HINT, find_problems
from i18n.translation_group import TranslationGroup
from utils.translations import _


def _group(en_text, **translations):
    g = TranslationGroup(en_text)
    g.default_locale = "en"
    g.add_translation("en", en_text)
    for locale, text in translations.items():
        g.add_translation(locale, text)
    return g


def test_valid_translation_has_no_findings():
    assert find_problems(_group("Hello {0}", de="Hallo {0}"), ["en", "de"]) == []


def test_findings_name_check_severity_and_locale():
    findings = find_problems(_group("Hello {0}", de="Hallo {1}"), ["en", "de", "fr"])
    assert [(f.check_id, f.severity, f.locale) for f in findings] == [
        ("missing", SEVERITY_ERROR, "fr"),
        ("placeholders", SEVERITY_ERROR, "de"),
    ]
    assert findings[0].description == _("Missing")


def test_findings_agree_with_the_group_checks():
    group = _group("Line\nHello {0}", de=" Zeile Hallo 0", fr="Ligne\nBonjour {0}")
    findings = find_problems(group, ["en", "de", "fr"])
    assert {f.check_id for f in findings} == {"placeholders", "braces", "outer_spaces", "newlines"}
    assert {f.locale for f in findings} == {"de"}


def test_changed_protected_text_is_a_hint():
    findings = find_problems(_group("Use --notes", de="--Notizen verwenden", fr="Utiliser --notes"), ["en", "de", "fr"])
    assert [(f.check_id, f.severity, f.locale) for f in findings] == [("protected_text", SEVERITY_HINT, "de")]

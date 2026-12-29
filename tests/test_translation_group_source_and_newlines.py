"""Tests for TranslationGroup.get_source_text and fix_invalid_explicit_newlines."""

from i18n.translation_group import TranslationGroup


def _group(msgid, values):
    g = TranslationGroup(msgid, is_in_base=True)
    g.default_locale = "en"
    g.values = dict(values)
    return g


class TestGetSourceText:
    def test_prefers_default_locale_over_english(self):
        g = _group("key", {"de": "Hallo", "en": "Hello"})
        assert g.get_source_text("de") == ("Hallo", "de")

    def test_falls_back_to_english_and_names_it(self):
        g = _group("key", {"de": "", "en": "Hello"})
        assert g.get_source_text("de") == ("Hello", "en")

    def test_falls_back_to_key_when_locale_has_no_entry(self):
        assert _group("Hello", {"fr": ""}).get_source_text("en") == ("Hello", "en")

    def test_empty_default_value_gives_no_source(self):
        assert _group("views.title", {"en": ""}).get_source_text("en") == ("", "en")

    def test_list_value_is_flattened(self):
        assert _group("days", {"en": ["Mon", "Tue"]}).get_source_text("en") == ("Mon\nTue", "en")


class TestFixInvalidExplicitNewlines:
    def test_literal_becomes_newline_when_counts_match(self):
        g = _group("a\nb", {"en": "a\nb", "fr": "c\\nd"})
        assert g.fix_invalid_explicit_newlines("en")
        assert g.values["fr"] == "c\nd"

    def test_literal_in_original_is_kept(self):
        g = _group("C:\\new", {"en": "C:\\new", "fr": "C:\\new"})
        assert not g.fix_invalid_explicit_newlines("en")
        assert g.values == {"en": "C:\\new", "fr": "C:\\new"}

    def test_original_without_newline_keeps_literal_and_reports_it(self):
        g = _group("Hello", {"en": "Hello", "fr": "Bon\\njour"})
        assert not g.fix_invalid_explicit_newlines("en")
        assert g.values["fr"] == "Bon\\njour"
        assert g.get_invalid_newline_locales() == ["fr"]

    def test_count_mismatch_is_left_alone(self):
        g = _group("a\nb", {"en": "a\nb", "fr": "c\\nd\\ne"})
        assert not g.fix_invalid_explicit_newlines("en")
        assert g.values["fr"] == "c\\nd\\ne"

    def test_default_locale_value_is_never_changed(self):
        g = _group("a\nb", {"de": "a\\nb", "fr": "c\\nd"})
        assert not g.fix_invalid_explicit_newlines("de")
        assert g.values["de"] == "a\\nb"

    def test_original_falls_back_to_msgid(self):
        g = _group("a\nb", {"fr": "c\\nd"})
        assert g.fix_invalid_explicit_newlines("en")
        assert g.values["fr"] == "c\nd"


class TestFixOuterWhitespace:
    def test_newlines_are_restored_as_newlines(self):
        g = _group("k", {"en": "\n\nDone.\n", "de": "Fertig.", "fr": "  Fini. ", "it": "", "es": "Listo."})
        assert g.fix_leading_and_trailing_spaces(["de", "fr", "it"])
        assert g.values == {
            "en": "\n\nDone.\n", "de": "\n\nFertig.\n", "fr": "\n\nFini.\n", "it": "", "es": "Listo.",
        }
        assert not g.fix_leading_and_trailing_spaces(["de", "fr", "it"])

    def test_extra_whitespace_is_removed(self):
        g = _group("k", {"en": "Done", "de": " Fertig\n"})
        assert g.fix_leading_and_trailing_spaces(["de"])
        assert g.values["de"] == "Fertig"

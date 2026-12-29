"""Tests for the JSON extraction translation relies on (no network, no PyQt6 dependency).

``get_json_value`` backs one-locale-at-a-time translation (the "translation" key);
``extract_json_object`` backs the per-key/all-locales mode (one key per locale).
"""

import pytest

from lib.llm import LLMResponseException, extract_json_object, get_json_value


class TestExtractJsonObject:
    def test_parses_plain_json_object(self):
        assert extract_json_object('{"es": "Hola", "fr": "Bonjour"}') == {"es": "Hola", "fr": "Bonjour"}

    def test_strips_code_fences_and_json_tag(self):
        assert extract_json_object('```json\n{"es": "Hola"}\n```') == {"es": "Hola"}

    def test_unescaped_newline_in_a_string(self):
        assert extract_json_object('{"es": "\n\nHola\n"}') == {"es": "\n\nHola\n"}

    def test_ignores_reasoning_and_surrounding_prose(self):
        text = '<think>{"es": "draft"}</think>Sure: {"es": "Hola"} - done.'
        assert extract_json_object(text) == {"es": "Hola"}

    def test_returns_none_for_empty_response(self):
        assert extract_json_object("") is None
        assert extract_json_object("   ") is None

    def test_returns_none_for_non_json_text(self):
        assert extract_json_object("Sure, here is your translation: Hola") is None

    def test_returns_none_for_json_array_not_object(self):
        assert extract_json_object("[1, 2, 3]") is None

    def test_returns_none_for_malformed_json(self):
        assert extract_json_object('{"es": "Hola",}') is None


class TestGetJsonValue:
    def test_exact_key_match(self):
        assert get_json_value('{"translation": "Hola"}', "translation") == "Hola"

    def test_key_match_ignores_case_and_punctuation(self):
        assert get_json_value('{"Translation_": "Hola"}', "translation") == "Hola"

    def test_fuzzy_key_fallback_for_close_match(self):
        # A transposition of "translation_result", close enough to match at this length.
        assert get_json_value('{"translation_resutl": "Hola"}', "translation_result") == "Hola"

    def test_missing_key_raises(self):
        with pytest.raises(LLMResponseException):
            get_json_value('{"totally_unrelated_field_name": "Hola"}', "translation")

    def test_malformed_json_raises(self):
        with pytest.raises(LLMResponseException):
            get_json_value("not json at all", "translation")

    def test_blank_key_is_rejected(self):
        with pytest.raises(ValueError):
            get_json_value('{"translation": "Hola"}', "")

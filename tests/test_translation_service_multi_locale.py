"""Tests for TranslationService.translate_with_llm_multi_locale (LLMTranslationMode.PER_KEY_ALL_LOCALES).

lib.translation_service imports lib.argos_translate, which is a PyQt6 QObject, so this follows
the same PyQt6-availability gating as tests/test_ui_smoke.py.
"""

import json
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PyQt6.QtWidgets import QApplication
    _HAS_PYQT6 = True
except Exception:
    QApplication = None
    _HAS_PYQT6 = False

from test_utils import isolated_settings_and_cache_env


@pytest.mark.skipif(not _HAS_PYQT6, reason="PyQt6 not installed in this environment")
class TestTranslateWithLlmMultiLocale:
    @classmethod
    def setup_class(cls):
        cls._app = QApplication.instance() or QApplication([])

    def setup_method(self):
        self._env_ctx = isolated_settings_and_cache_env(prefix=".tmp_multi_locale_test_")
        self._env_ctx.__enter__()

        from lib.translation_service import TranslationService

        self.service = TranslationService(default_locale="en")

    def teardown_method(self):
        del self.service
        self._env_ctx.__exit__(None, None, None)

    def _stub_llm_multi(self, result_or_exception):
        """Make the multi-locale model answer with *result_or_exception*: a dict is sent back
        as JSON text, None as a reply with no JSON object, an exception is raised."""
        def fake_generate_text(prompt, **kwargs):
            if isinstance(result_or_exception, Exception):
                raise result_or_exception
            if result_or_exception is None:
                return "Sorry, I cannot help with that."
            return json.dumps(result_or_exception, ensure_ascii=False)

        self.service.llm_multi.generate_text = fake_generate_text

    def test_uses_a_separate_llm_instance_from_single_locale_mode(self):
        assert self.service.llm_multi is not self.service.llm

    def test_maps_each_locale_from_response(self):
        self._stub_llm_multi({"es": "Hola", "fr": "Bonjour", "de": "Hallo"})
        result = self.service.translate_with_llm_multi_locale("Hello", ["es", "fr", "de"])
        assert result == {"es": "Hola", "fr": "Bonjour", "de": "Hallo"}

    def test_empty_target_locales_returns_empty_dict_without_calling_llm(self):
        calls = []
        self.service.llm_multi.generate_text = lambda prompt, **kwargs: calls.append(prompt) or "{}"
        assert self.service.translate_with_llm_multi_locale("Hello", []) == {}
        assert calls == []

    def test_missing_locale_in_response_maps_to_empty_string(self):
        self._stub_llm_multi({"es": "Hola"})
        result = self.service.translate_with_llm_multi_locale("Hello", ["es", "fr"])
        assert result["es"] == "Hola"
        assert result["fr"] == ""

    def test_case_insensitive_locale_key_fallback(self):
        self._stub_llm_multi({"ES": "Hola"})
        result = self.service.translate_with_llm_multi_locale("Hello", ["es"])
        assert result["es"] == "Hola"

    def test_llm_exception_returns_all_empty_without_raising(self):
        self._stub_llm_multi(RuntimeError("boom"))
        result = self.service.translate_with_llm_multi_locale("Hello", ["es", "fr"])
        assert result == {"es": "", "fr": ""}

    def test_none_parsed_response_returns_all_empty(self):
        self._stub_llm_multi(None)
        result = self.service.translate_with_llm_multi_locale("Hello", ["es", "fr"])
        assert result == {"es": "", "fr": ""}

    def test_cjk_heavy_text_rejected_for_non_cjk_locale(self):
        self.service.set_cjk_reject_threshold_percentage(30)
        self._stub_llm_multi({"es": "你好世界你好世界"})
        result = self.service.translate_with_llm_multi_locale("Hello", ["es"])
        assert result["es"] == ""

    def test_cjk_text_kept_for_cjk_target_locale(self):
        self.service.set_cjk_reject_threshold_percentage(30)
        self._stub_llm_multi({"ja": "こんにちは"})
        result = self.service.translate_with_llm_multi_locale("Hello", ["ja"])
        assert result["ja"] == "こんにちは"

    def test_other_locales_in_batch_unaffected_by_one_locale_failing_cjk_filter(self):
        self.service.set_cjk_reject_threshold_percentage(30)
        self._stub_llm_multi({"es": "你好世界你好世界", "fr": "Bonjour"})
        result = self.service.translate_with_llm_multi_locale("Hello", ["es", "fr"])
        assert result["es"] == ""
        assert result["fr"] == "Bonjour"

    def test_prompt_lists_every_target_locale_and_context(self):
        captured = {}

        def fake_generate_text(prompt, **kwargs):
            captured["query"] = prompt
            return json.dumps({"es": "Hola", "fr": "Bonjour"})

        self.service.llm_multi.generate_text = fake_generate_text
        self.service.translate_with_llm_multi_locale("Hello", ["es", "fr"], context="greeting")
        assert "es, fr" in captured["query"]
        assert "greeting" in captured["query"]

    def test_prompt_names_the_given_source_locale(self):
        prompts = []

        def fake_generate_text(prompt, **kwargs):
            prompts.append(prompt)
            return json.dumps({"es": "Hola"})

        self.service.set_prompt_template_multi_locale("from {source_locale} to {target_locales}: {source_text}")
        self.service.llm_multi.generate_text = fake_generate_text
        self.service.translate_with_llm_multi_locale("Hallo", ["es"], source_locale="de")
        self.service.translate_with_llm_multi_locale("Hello", ["es"])
        assert prompts[0].startswith("from de to")
        assert prompts[1].startswith("from en to")

    def test_set_llm_model_multi_locale_updates_only_the_multi_locale_client(self):
        original_single = self.service.llm.model_name
        self.service.set_llm_model_multi_locale("gpt-oss:120b-cloud")
        assert self.service.llm_multi.model_name == "gpt-oss:120b-cloud"
        assert self.service.llm.model_name == original_single

    def test_custom_multi_locale_prompt_template_is_used(self):
        captured = {}

        def fake_generate_text(prompt, **kwargs):
            captured["query"] = prompt
            return json.dumps({"es": "Hola"})

        self.service.set_prompt_template_multi_locale(
            "CUSTOM PROMPT: {source_text} -> {target_locales} (from {source_locale}) {context}"
        )
        self.service.llm_multi.generate_text = fake_generate_text
        self.service.translate_with_llm_multi_locale("Hello", ["es"])

        assert captured["query"].startswith("CUSTOM PROMPT: Hello -> es (from en)")

    def test_custom_template_missing_a_referenced_variable_falls_back_to_default(self):
        captured = {}

        def fake_generate_text(prompt, **kwargs):
            captured["query"] = prompt
            return json.dumps({"es": "Hola"})

        # {locale_typo} isn't a variable this method supplies, so .format() raises KeyError and
        # the service should fall back to the built-in default template rather than crashing.
        self.service.set_prompt_template_multi_locale("Broken template with {locale_typo}")
        self.service.llm_multi.generate_text = fake_generate_text
        result = self.service.translate_with_llm_multi_locale("Hello", ["es"])

        assert result == {"es": "Hola"}
        assert "Broken template" not in captured["query"]
        assert "Translate the following text" in captured["query"]  # from the default template

    @pytest.mark.parametrize("template", ["keep {0}", "a { brace", "a } brace", "{source_text.missing}", "{source_text[a]}"])
    def test_faulty_custom_template_falls_back_to_default_in_both_modes(self, template):
        self.service.prompt_template = template
        self.service.set_prompt_template_multi_locale(template)

        single = self.service._create_translation_prompt("Hello", "en", "es")
        multi = self.service._create_multi_locale_translation_prompt("Hello", "en", ["es"])

        assert single.startswith("Translate the following text") and "Hello" in single
        assert multi.startswith("Translate the following text") and "Hello" in multi

    def test_set_prompt_template_multi_locale_back_to_none_restores_default(self):
        from lib.translation_service import TranslationService

        self.service.set_prompt_template_multi_locale("CUSTOM {source_text} {target_locales}")
        self.service.set_prompt_template_multi_locale(None)

        captured = {}

        def fake_generate_text(prompt, **kwargs):
            captured["query"] = prompt
            return json.dumps({"es": "Hola"})

        self.service.llm_multi.generate_text = fake_generate_text
        self.service.translate_with_llm_multi_locale("Hello", ["es"])

        assert captured["query"] == TranslationService.DEFAULT_MULTI_LOCALE_PROMPT_TEMPLATE.format(
            source_locale="en", target_locales="es", source_text="Hello", context=""
        )

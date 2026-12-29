"""Prompt templates for LLM translation requests: the defaults and what counts as one."""

from dataclasses import dataclass
from typing import Optional, Tuple

DEFAULT_PROMPT_TEMPLATE = """Translate the following text from {source_locale} to {target_locale}.
Return the response as a JSON object with a single key "translation" containing the translated text.

Source text: {source_text}

{context}

Rules:
1. Maintain any placeholders like {{0}}, {{1}}, %s, %d, etc.
2. Preserve any special characters or formatting
3. Keep the same tone and style as the original
4. Leave command line options, commands, file names and environment variables exactly as they are. If the context has project rules, follow them
5. Where possible, try to match the length of the source text in the target language, to help keep UI layouts consistent

Return only the JSON object, no additional text."""

# For LLMTranslationMode.PER_KEY_ALL_LOCALES. Has to ask for one JSON object keyed by
# {target_locales}, which is the shape the response is parsed with.
DEFAULT_MULTI_LOCALE_PROMPT_TEMPLATE = """Translate the following text from {source_locale} into every one of the target locales listed below.
Return the response as a single JSON object whose keys are exactly the target locale codes listed below and whose values are the translated text for that locale.

Source text: {source_text}

Target locales (use exactly these as the JSON keys): {target_locales}

{context}

Rules:
1. Maintain any placeholders like {{0}}, {{1}}, %s, %d, etc.
2. Preserve any special characters or formatting
3. Keep the same tone and style as the original
4. Leave command line options, commands, file names and environment variables exactly as they are. If the context has project rules, follow them
5. Where possible, try to match the length of the source text in each target language, to help keep UI layouts consistent
6. Return exactly one key per target locale listed above, and no other keys

Return only the JSON object, no additional text."""

# Defaults of earlier versions. Settings files can contain a copy of one that nobody edited, so
# a default that is changed has to be added here.
_FORMER_MULTI_LOCALE_PROMPT_TEMPLATES = (
    """Translate the following text from {source_locale} into every one of the target locales listed below.
Return the response as a single JSON object whose keys are exactly the target locale codes listed below and whose values are the translated text for that locale.

Source text: {source_text}

Target locales (use exactly these as the JSON keys): {target_locales}

{context}

Rules:
1. Maintain any placeholders like {{0}}, {{1}}, %s, %d, etc.
2. Preserve any special characters or formatting
3. Keep the same tone and style as the original
4. If the text contains technical terms, translate them appropriately for each target language
5. Where possible, try to match the length of the source text in each target language, to help keep UI layouts consistent
6. Return exactly one key per target locale listed above, and no other keys

Return only the JSON object, no additional text.""",
)

_FORMER_PROMPT_TEMPLATES = (
    """Translate the following text from {source_locale} to {target_locale}.
Return the response as a JSON object with a single key "translation" containing the translated text.

Source text: {source_text}

{context}

Rules:
1. Maintain any placeholders like {{0}}, {{1}}, %s, %d, etc.
2. Preserve any special characters or formatting
3. Keep the same tone and style as the original
4. If the text contains technical terms, translate them appropriately for the target language

Return only the JSON object, no additional text.""",
    """Translate the following text from {source_locale} to {target_locale}.
Return the response as a JSON object with a single key "translation" containing the translated text.

Source text: {source_text}

{context}

Rules:
1. Maintain any placeholders like {{0}}, {{1}}, %s, %d, etc.
2. Preserve any special characters or formatting
3. Keep the same tone and style as the original
4. If the text contains technical terms, translate them appropriately for the target language
5. Where possible, try to match the length of the source text in the target language, to help keep UI layouts consistent

Return only the JSON object, no additional text.""",
)


def _normalized(template: str) -> str:
    """Template without differences in line endings and trailing whitespace."""
    return "\n".join(line.rstrip() for line in template.splitlines()).rstrip()


@dataclass(frozen=True)
class PromptTemplate:
    """One kind of template: the settings key it is stored under and its defaults."""

    key: str
    default: str
    former_defaults: Tuple[str, ...] = ()

    def is_default(self, template: str) -> bool:
        """True for the default and for those of earlier versions."""
        known = (self.default, *self.former_defaults)
        return _normalized(template) in {_normalized(text) for text in known}

    def resolve(self, stored) -> Optional[str]:
        """The template a stored value stands for; None if there is no usable value.

        A copy of any default stands for the current default.
        """
        if not isinstance(stored, str) or not stored.strip():
            return None
        return self.default if self.is_default(stored) else stored


SINGLE_LOCALE_TEMPLATE = PromptTemplate(
    "llm_prompt_template", DEFAULT_PROMPT_TEMPLATE, _FORMER_PROMPT_TEMPLATES
)
MULTI_LOCALE_TEMPLATE = PromptTemplate(
    "llm_prompt_template_multi_locale", DEFAULT_MULTI_LOCALE_PROMPT_TEMPLATE, _FORMER_MULTI_LOCALE_PROMPT_TEMPLATES
)

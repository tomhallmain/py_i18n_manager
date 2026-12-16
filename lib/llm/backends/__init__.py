"""Backend selection by LLMSettings.backend."""

from __future__ import annotations

from typing import Optional

from lib.llm.backends.base import Backend, HealthStatus
from lib.llm.errors import LLMUnavailable
from lib.llm.settings import (
    BACKEND_ANTHROPIC,
    BACKEND_OLLAMA,
    BACKEND_OPENAI_COMPATIBLE,
    LLMSettings,
)
from lib.llm.transport import Opener
from utils.translations import _

__all__ = ["Backend", "HealthStatus", "create_backend"]


def create_backend(settings: LLMSettings, opener: Optional[Opener] = None) -> Backend:
    if settings.backend == BACKEND_OPENAI_COMPATIBLE:
        from lib.llm.backends.openai_compat import OpenAICompatibleBackend
        return OpenAICompatibleBackend(settings, opener)
    if settings.backend == BACKEND_OLLAMA:
        from lib.llm.backends.ollama import OllamaBackend
        return OllamaBackend(settings, opener)
    if settings.backend == BACKEND_ANTHROPIC:
        from lib.llm.backends.anthropic import AnthropicBackend
        return AnthropicBackend(settings, opener)
    raise LLMUnavailable(_("The LLM backend \"{0}\" is not available yet").format(settings.backend))

"""Client for LLM servers: Basalt, llama.cpp, LM Studio, vLLM (OpenAI-compatible),
Ollama and Anthropic.

Imports from the app only utils.logging_setup and utils.translations, and
takes its configuration as LLMSettings (built in utils.llm_config), so it can
move into a package of its own.
"""

from lib.llm.backends import HealthStatus
from lib.llm.cancel import CancelToken
from lib.llm.client import (
    PRIORITY_BACKGROUND,
    PRIORITY_INTERACTIVE,
    LLMClient,
    create_client,
    reset_shared_state,
)
from lib.llm.errors import (
    LLMBatchStoppingException,
    LLMDailyLimitReached,
    LLMGenerationCancelled,
    LLMResponseException,
    LLMServerFailing,
    LLMUnavailable,
)
from lib.llm.json_extract import extract_json_object, get_json_value
from lib.llm.postprocess import clean_response, split_thinking, strip_thinking_blocks
from lib.llm.redundancy import DefaultRedundancyPolicy, RedundancyPolicy, RedundancyVerdict
from lib.llm.settings import LLMSettings
from lib.llm.transport import HTTPStatusError, LLMForbiddenException, LLMRateLimitException
from lib.llm.types import (
    BackendCapabilities,
    ContentPart,
    Delta,
    Final,
    GenerationRequest,
    GenerationResult,
    Message,
    StreamChunk,
    TokenLogprob,
    Usage,
)

__all__ = [
    "PRIORITY_BACKGROUND",
    "PRIORITY_INTERACTIVE",
    "HealthStatus",
    "LLMClient",
    "create_client",
    "reset_shared_state",
    "BackendCapabilities",
    "CancelToken",
    "ContentPart",
    "DefaultRedundancyPolicy",
    "Delta",
    "Final",
    "GenerationRequest",
    "GenerationResult",
    "HTTPStatusError",
    "LLMBatchStoppingException",
    "LLMDailyLimitReached",
    "LLMForbiddenException",
    "LLMGenerationCancelled",
    "LLMRateLimitException",
    "LLMResponseException",
    "LLMServerFailing",
    "LLMSettings",
    "LLMUnavailable",
    "Message",
    "RedundancyPolicy",
    "RedundancyVerdict",
    "StreamChunk",
    "TokenLogprob",
    "Usage",
    "clean_response",
    "extract_json_object",
    "get_json_value",
    "split_thinking",
    "strip_thinking_blocks",
]

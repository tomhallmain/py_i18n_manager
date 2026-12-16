"""Exceptions raised by the LLM package."""


class LLMResponseException(Exception):
    """A generation failed: connection refused, HTTP error, timeout or an
    unusable response."""


class LLMUnavailable(LLMResponseException):
    """The backend, the model or a required capability (images, video) is not
    available, so the request was not sent."""


class LLMBatchStoppingException(LLMResponseException):
    """A failure that the next request would repeat (rate limit, missing
    subscription, daily limit, a server failing repeatedly), so a caller
    running a batch of requests stops the batch."""


class LLMServerFailing(LLMUnavailable, LLMBatchStoppingException):
    """The server failed several times in a row; requests are refused until
    a pause has passed."""


class LLMDailyLimitReached(LLMUnavailable, LLMBatchStoppingException):
    """The daily request limit for a server on another machine is reached."""


class LLMGenerationCancelled(Exception):
    """The caller cancelled the generation through its CancelToken.

    Not a subclass of LLMResponseException: a cancellation is not a backend
    failure and must not count towards a client's failure threshold."""

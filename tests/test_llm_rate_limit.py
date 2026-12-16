"""Tests for the LLM client's HTTP error mapping: 429 (rate limited) and 403 (forbidden, e.g. a
model that requires a paid subscription the account doesn't have) both need to stop a batch
run rather than be treated like an ordinary per-item failure, as do the daily request limit and
a server that keeps failing.

No network and no PyQt6 dependency: requests go to a fake opener.
"""

import io
import json
import urllib.error
from email.message import Message

import pytest

from lib.llm import (
    GenerationRequest,
    LLMBatchStoppingException,
    LLMClient,
    LLMDailyLimitReached,
    LLMForbiddenException,
    LLMRateLimitException,
    LLMResponseException,
    LLMServerFailing,
    LLMSettings,
    Message as LLMMessage,
    reset_shared_state,
)
from lib.llm import usage
from lib.llm.client import FAILURE_THRESHOLD


@pytest.fixture(autouse=True)
def _fresh_llm_state():
    reset_shared_state()
    usage.reset_usage()
    yield
    reset_shared_state()
    usage.reset_usage()


def _http_error(code=429, msg="Too Many Requests", body=b"", headers=None):
    hdrs = Message()
    for key, value in (headers or {}).items():
        hdrs[key] = value
    return urllib.error.HTTPError(
        url="http://127.0.0.1:8080/v1/chat/completions",
        code=code,
        msg=msg,
        hdrs=hdrs,
        fp=io.BytesIO(body),
    )


def _raising_opener(err):
    def _open(req, timeout=None):
        raise err
    return _open


def _client(opener, state_key, **settings):
    return LLMClient(
        LLMSettings(model="test-model", state_key=state_key, **settings), opener=opener
    )


def _request():
    return GenerationRequest([LLMMessage.user("hello")])


class TestExceptionHierarchy:
    def test_batch_stopping_errors(self):
        for cls in (LLMRateLimitException, LLMForbiddenException, LLMDailyLimitReached, LLMServerFailing):
            assert issubclass(cls, LLMBatchStoppingException)
        assert issubclass(LLMBatchStoppingException, LLMResponseException)


class TestRateLimit:
    def test_429_raises_rate_limit_exception_with_server_message(self):
        err = _http_error(code=429, body=json.dumps({"error": "slow down"}).encode())
        client = _client(_raising_opener(err), "rate-limit-1")

        with pytest.raises(LLMRateLimitException) as exc_info:
            client.generate(_request())
        assert "slow down" in str(exc_info.value)
        assert "429" in str(exc_info.value)

    def test_openai_style_error_body(self):
        body = json.dumps({"error": {"message": "quota exceeded", "type": "rate_limit"}}).encode()
        client = _client(_raising_opener(_http_error(code=429, body=body)), "rate-limit-2")

        with pytest.raises(LLMRateLimitException) as exc_info:
            client.generate(_request())
        assert "quota exceeded" in str(exc_info.value)

    def test_retry_after_is_included(self):
        err = _http_error(code=429, body=b"{}", headers={"Retry-After": "30"})
        client = _client(_raising_opener(err), "rate-limit-3")

        with pytest.raises(LLMRateLimitException) as exc_info:
            client.generate(_request())
        assert "30" in str(exc_info.value)

    def test_tolerates_non_json_and_empty_bodies(self):
        for i, body in enumerate((b"not json", b"")):
            client = _client(_raising_opener(_http_error(code=429, body=body)), f"rate-limit-4-{i}")
            with pytest.raises(LLMRateLimitException) as exc_info:
                client.generate(_request())
            assert "429" in str(exc_info.value)

    def test_other_http_errors_are_not_batch_stopping(self):
        err = _http_error(code=500, msg="Internal Server Error", body=b'{"error": "internal error"}')
        client = _client(_raising_opener(err), "rate-limit-5")

        with pytest.raises(LLMResponseException) as exc_info:
            client.generate(_request())
        assert not isinstance(exc_info.value, LLMBatchStoppingException)

    def test_failure_count_increments_on_rate_limit(self):
        client = _client(_raising_opener(_http_error(code=429, body=b"{}")), "rate-limit-6")

        assert client.failure_count() == 0
        with pytest.raises(LLMRateLimitException):
            client.generate(_request())
        assert client.failure_count() == 1


class TestForbidden:
    def test_403_raises_forbidden_exception(self):
        err = _http_error(
            code=403,
            msg="Forbidden",
            body=json.dumps({"error": "this model requires a subscription"}).encode(),
        )
        client = _client(_raising_opener(err), "forbidden-1")

        with pytest.raises(LLMForbiddenException) as exc_info:
            client.generate(_request())
        assert "requires a subscription" in str(exc_info.value)
        assert "403" in str(exc_info.value)

    def test_403_message_has_no_retry_after_even_if_header_present(self):
        # A 403 is permanent (wrong plan/auth), not transient - retrying after a delay wouldn't
        # help, so unlike 429 the message doesn't suggest one even if a header is present.
        err = _http_error(code=403, body=b"{}", headers={"Retry-After": "30"})
        client = _client(_raising_opener(err), "forbidden-2")

        with pytest.raises(LLMForbiddenException) as exc_info:
            client.generate(_request())
        assert "30" not in str(exc_info.value)


class TestOtherBatchStoppingFailures:
    def test_repeated_failures_raise_server_failing_without_a_request(self):
        calls = []

        def opener(req, timeout=None):
            calls.append(req)
            raise _http_error(code=500, body=b"{}")

        client = _client(opener, "failing-1")
        for _i in range(FAILURE_THRESHOLD):
            with pytest.raises(LLMResponseException):
                client.generate(_request())
        sent = len(calls)

        with pytest.raises(LLMServerFailing):
            client.generate(_request())
        assert len(calls) == sent

    def test_daily_limit_for_a_remote_server(self, tmp_path):
        def opener(req, timeout=None):
            raise AssertionError("no request should be sent past the daily limit")

        settings = dict(base_url="https://llm.example.com/v1", daily_request_limit=1, history_dir=str(tmp_path))
        client = _client(_raising_opener(_http_error(code=500, body=b"{}")), "limit-1", **settings)
        with pytest.raises(LLMResponseException):
            client.generate(_request())

        client = _client(opener, "limit-2", **settings)
        with pytest.raises(LLMDailyLimitReached):
            client.generate(_request())

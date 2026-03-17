"""
Tests for collectors/utils.py — covering uncovered code paths
"""
import json
import logging
import time
import urllib.error
from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum
from io import BytesIO
from unittest.mock import MagicMock, patch, call

import pytest
import requests
from requests.exceptions import (
    ConnectionError as RequestsConnectionError,
    RequestException,
    Timeout as RequestsTimeout,
)

from collectors.utils import (
    CollectorError,
    HTTPRequestError,
    IdempotencyCache,
    RetryExhaustedError,
    SerializationError,
    configure_logging,
    execute_with_retry,
    fetch_json,
    format_user_agent,
    generate_idempotency_key,
    get_requests_session,
    http_get,
    http_post,
    log_debug,
    log_error,
    log_info,
    retry_with_backoff,
    safe_json_dumps,
    safe_json_loads,
    urllib_get,
)


# ---------------------------------------------------------------------------
# configure_logging tests (lines 91-98)
# ---------------------------------------------------------------------------

class TestConfigureLogging:
    def test_basic_call(self):
        configure_logging(level=logging.DEBUG)

    def test_with_custom_format(self):
        configure_logging(format_string="%(message)s")

    def test_with_log_file(self, tmp_path):
        log_file = str(tmp_path / "test.log")
        configure_logging(log_file=log_file)


# ---------------------------------------------------------------------------
# http_get tests (lines 187-220)
# ---------------------------------------------------------------------------

class TestHttpGet:
    def _mock_session(self, status_code=200, text="OK"):
        session = MagicMock()
        resp = MagicMock()
        resp.status_code = status_code
        resp.text = text
        if status_code >= 400:
            resp.raise_for_status.side_effect = requests.exceptions.HTTPError(
                response=resp
            )
        else:
            resp.raise_for_status.return_value = None
        session.get.return_value = resp
        return session, resp

    def test_successful_get(self):
        session, resp = self._mock_session(200)
        result = http_get("http://example.com", session=session)
        assert result is resp

    def test_http_error_raises_http_request_error(self):
        session, _ = self._mock_session(404)
        with pytest.raises(HTTPRequestError) as exc_info:
            http_get("http://example.com", session=session)
        assert exc_info.value.status_code == 404

    def test_http_error_contains_url(self):
        session, _ = self._mock_session(500)
        with pytest.raises(HTTPRequestError) as exc_info:
            http_get("http://example.com", session=session)
        assert exc_info.value.url == "http://example.com"

    def test_raise_for_status_false_no_exception(self):
        session, _ = self._mock_session(404)
        # Even with 404, no exception if raise_for_status=False
        result = http_get("http://example.com", session=session, raise_for_status=False)
        assert result is not None

    def test_timeout_raises_http_request_error(self):
        session = MagicMock()
        session.get.side_effect = RequestsTimeout("timed out")
        with pytest.raises(HTTPRequestError, match="timeout"):
            http_get("http://example.com", session=session)

    def test_connection_error_raises_http_request_error(self):
        session = MagicMock()
        session.get.side_effect = RequestsConnectionError("refused")
        with pytest.raises(HTTPRequestError, match="Connection error"):
            http_get("http://example.com", session=session)

    def test_request_exception_raises_http_request_error(self):
        session = MagicMock()
        session.get.side_effect = RequestException("generic error")
        with pytest.raises(HTTPRequestError, match="Request failed"):
            http_get("http://example.com", session=session)

    def test_adds_user_agent_header(self):
        session, _ = self._mock_session(200)
        http_get("http://example.com", session=session)
        call_kwargs = session.get.call_args[1]
        assert "User-Agent" in call_kwargs["headers"]

    def test_preserves_existing_user_agent(self):
        session, _ = self._mock_session(200)
        http_get("http://example.com", session=session,
                 headers={"User-Agent": "MyBot/1.0"})
        call_kwargs = session.get.call_args[1]
        assert call_kwargs["headers"]["User-Agent"] == "MyBot/1.0"

    def test_creates_session_if_not_provided(self):
        with patch("collectors.utils.get_requests_session") as mock_session_factory:
            mock_sess = MagicMock()
            resp = MagicMock()
            resp.status_code = 200
            resp.raise_for_status.return_value = None
            mock_sess.get.return_value = resp
            mock_session_factory.return_value = mock_sess
            http_get("http://example.com")
            mock_session_factory.assert_called_once()


# ---------------------------------------------------------------------------
# http_post tests (lines 253-301)
# ---------------------------------------------------------------------------

class TestHttpPost:
    def _mock_session(self, status_code=200):
        session = MagicMock()
        resp = MagicMock()
        resp.status_code = status_code
        resp.text = "OK"
        if status_code >= 400:
            resp.raise_for_status.side_effect = requests.exceptions.HTTPError(
                response=resp
            )
        else:
            resp.raise_for_status.return_value = None
        session.post.return_value = resp
        return session, resp

    def test_successful_post(self):
        session, resp = self._mock_session(200)
        result = http_post("http://example.com", session=session)
        assert result is resp

    def test_http_error_raises(self):
        session, _ = self._mock_session(400)
        with pytest.raises(HTTPRequestError):
            http_post("http://example.com", session=session)

    def test_timeout_raises(self):
        session = MagicMock()
        session.post.side_effect = RequestsTimeout("timeout")
        with pytest.raises(HTTPRequestError, match="timeout"):
            http_post("http://example.com", session=session)

    def test_connection_error_raises(self):
        session = MagicMock()
        session.post.side_effect = RequestsConnectionError("refused")
        with pytest.raises(HTTPRequestError, match="Connection error"):
            http_post("http://example.com", session=session)

    def test_request_exception_raises(self):
        session = MagicMock()
        session.post.side_effect = RequestException("error")
        with pytest.raises(HTTPRequestError, match="Request failed"):
            http_post("http://example.com", session=session)

    def test_raise_for_status_false(self):
        session, _ = self._mock_session(500)
        result = http_post("http://example.com", session=session, raise_for_status=False)
        assert result is not None

    def test_adds_user_agent(self):
        session, _ = self._mock_session(200)
        http_post("http://example.com", session=session)
        call_kwargs = session.post.call_args[1]
        assert "User-Agent" in call_kwargs["headers"]

    def test_json_data_passed(self):
        session, _ = self._mock_session(200)
        http_post("http://example.com", json_data={"key": "val"}, session=session)
        call_kwargs = session.post.call_args[1]
        assert call_kwargs["json"] == {"key": "val"}


# ---------------------------------------------------------------------------
# urllib_get tests (lines 328-363)
# ---------------------------------------------------------------------------

class TestUrllibGet:
    def _mock_urlopen(self, data=b"response"):
        cm = MagicMock()
        cm.__enter__ = MagicMock(return_value=cm)
        cm.__exit__ = MagicMock(return_value=False)
        cm.read.return_value = data
        return cm

    @patch("collectors.utils.urlopen")
    def test_successful_get(self, mock_urlopen):
        mock_urlopen.return_value = self._mock_urlopen(b"hello")
        result = urllib_get("http://example.com")
        assert result == b"hello"

    @patch("collectors.utils.urlopen")
    def test_http_error_raises(self, mock_urlopen):
        mock_urlopen.side_effect = urllib.error.HTTPError(
            "http://example.com", 404, "Not Found", {}, None
        )
        with pytest.raises(HTTPRequestError, match="HTTP 404"):
            urllib_get("http://example.com")

    @patch("collectors.utils.urlopen")
    def test_url_error_raises(self, mock_urlopen):
        mock_urlopen.side_effect = urllib.error.URLError("connection refused")
        with pytest.raises(HTTPRequestError, match="URL error"):
            urllib_get("http://example.com")

    @patch("collectors.utils.urlopen")
    def test_unexpected_error_raises(self, mock_urlopen):
        mock_urlopen.side_effect = Exception("unknown error")
        with pytest.raises(HTTPRequestError, match="Request failed"):
            urllib_get("http://example.com")

    @patch("collectors.utils.urlopen")
    def test_adds_user_agent(self, mock_urlopen):
        mock_urlopen.return_value = self._mock_urlopen(b"data")
        urllib_get("http://example.com")
        req = mock_urlopen.call_args[0][0]
        # urllib.request.Request capitalizes header names
        header_keys = {k.lower() for k in req.headers.keys()}
        assert "user-agent" in header_keys


# ---------------------------------------------------------------------------
# retry_with_backoff tests (lines 404-428)
# ---------------------------------------------------------------------------

class TestRetryWithBackoff:
    @patch("collectors.utils.time.sleep")
    def test_success_on_first_try(self, mock_sleep):
        @retry_with_backoff(max_retries=3)
        def always_succeeds():
            return "ok"

        result = always_succeeds()
        assert result == "ok"
        mock_sleep.assert_not_called()

    @patch("collectors.utils.time.sleep")
    def test_retries_on_failure(self, mock_sleep):
        call_count = [0]

        @retry_with_backoff(max_retries=2, backoff_factor=0.01)
        def fails_twice():
            call_count[0] += 1
            if call_count[0] < 3:
                raise ValueError("fail")
            return "success"

        result = fails_twice()
        assert result == "success"
        assert call_count[0] == 3

    @patch("collectors.utils.time.sleep")
    def test_raises_retry_exhausted_after_max_retries(self, mock_sleep):
        @retry_with_backoff(max_retries=2, backoff_factor=0.01)
        def always_fails():
            raise ValueError("always fail")

        with pytest.raises(RetryExhaustedError):
            always_fails()

    @patch("collectors.utils.time.sleep")
    def test_calls_on_retry_callback(self, mock_sleep):
        callback_calls = []

        def on_retry(exc, attempt):
            callback_calls.append(attempt)

        @retry_with_backoff(max_retries=2, backoff_factor=0.01, on_retry=on_retry)
        def always_fails():
            raise ValueError("fail")

        with pytest.raises(RetryExhaustedError):
            always_fails()

        assert len(callback_calls) > 0

    @patch("collectors.utils.time.sleep")
    def test_only_catches_specified_exceptions(self, mock_sleep):
        @retry_with_backoff(max_retries=3, exceptions=(ValueError,), backoff_factor=0.01)
        def raises_type_error():
            raise TypeError("not caught")

        with pytest.raises(TypeError):
            raises_type_error()

        mock_sleep.assert_not_called()


# ---------------------------------------------------------------------------
# execute_with_retry tests (lines 486-488)
# ---------------------------------------------------------------------------

class TestExecuteWithRetry:
    @patch("collectors.utils.time.sleep")
    def test_success(self, mock_sleep):
        def add(a, b):
            return a + b

        result = execute_with_retry(add, 2, 3, max_retries=2, backoff_factor=0.01)
        assert result == 5

    @patch("collectors.utils.time.sleep")
    def test_retries_on_exception(self, mock_sleep):
        call_count = [0]

        def flaky():
            call_count[0] += 1
            if call_count[0] < 3:
                raise RequestException("fail")
            return "done"

        result = execute_with_retry(
            flaky, max_retries=3, backoff_factor=0.01,
            exceptions=(RequestException,)
        )
        assert result == "done"

    @patch("collectors.utils.time.sleep")
    def test_raises_retry_exhausted(self, mock_sleep):
        def always_fails():
            raise RequestException("fail")

        with pytest.raises(RetryExhaustedError):
            execute_with_retry(
                always_fails, max_retries=2, backoff_factor=0.01,
                exceptions=(RequestException,)
            )


# ---------------------------------------------------------------------------
# safe_json_loads tests (lines 510-518)
# ---------------------------------------------------------------------------

class TestSafeJsonLoads:
    def test_valid_json_string(self):
        result = safe_json_loads('{"key": "value"}')
        assert result == {"key": "value"}

    def test_valid_json_bytes(self):
        result = safe_json_loads(b'{"key": "value"}')
        assert result == {"key": "value"}

    def test_invalid_json_returns_default(self):
        result = safe_json_loads("not json{{{", default={})
        assert result == {}

    def test_invalid_json_returns_none_by_default(self):
        result = safe_json_loads("not json")
        assert result is None

    def test_invalid_json_raises_on_error(self):
        with pytest.raises(SerializationError, match="Failed to parse JSON"):
            safe_json_loads("bad json", raise_on_error=True)

    def test_invalid_bytes_encoding_returns_default(self):
        result = safe_json_loads(b"\xff\xfe invalid", default="fallback")
        assert result == "fallback"


# ---------------------------------------------------------------------------
# safe_json_dumps tests (lines 549-566)
# ---------------------------------------------------------------------------

class TestSafeJsonDumps:
    def test_simple_dict(self):
        result = safe_json_dumps({"key": "value"})
        assert json.loads(result) == {"key": "value"}

    def test_with_indent(self):
        result = safe_json_dumps({"k": "v"}, indent=2)
        assert "\n" in result

    def test_datetime_serialization(self):
        dt = datetime(2024, 1, 15, 10, 30, 0)
        result = safe_json_dumps({"ts": dt})
        assert "2024-01-15" in result

    def test_date_serialization(self):
        d = date(2024, 6, 1)
        result = safe_json_dumps({"d": d})
        assert "2024-06-01" in result

    def test_enum_serialization(self):
        class Color(Enum):
            RED = "red"

        result = safe_json_dumps({"color": Color.RED})
        data = json.loads(result)
        assert data["color"] == "red"

    def test_dataclass_serialization(self):
        @dataclass
        class Item:
            name: str
            count: int

        result = safe_json_dumps(Item(name="test", count=5))
        data = json.loads(result)
        assert data["name"] == "test"

    def test_non_serializable_returns_default(self):
        # Pass something totally non-serializable
        class Weird:
            pass

        result = safe_json_dumps({"obj": Weird()}, default="fallback")
        assert result == "fallback"

    def test_non_serializable_raises_on_error(self):
        class Weird:
            pass

        with pytest.raises(SerializationError):
            safe_json_dumps({"obj": Weird()}, raise_on_error=True)


# ---------------------------------------------------------------------------
# generate_idempotency_key tests (line 596)
# ---------------------------------------------------------------------------

class TestGenerateIdempotencyKey:
    def test_returns_string(self):
        key = generate_idempotency_key("arg1", key="val")
        assert isinstance(key, str)
        assert len(key) == 64  # sha256 hex

    def test_deterministic(self):
        k1 = generate_idempotency_key("http://example.com", limit=10)
        k2 = generate_idempotency_key("http://example.com", limit=10)
        assert k1 == k2

    def test_different_args_different_key(self):
        k1 = generate_idempotency_key("http://a.com")
        k2 = generate_idempotency_key("http://b.com")
        assert k1 != k2


# ---------------------------------------------------------------------------
# IdempotencyCache tests (lines 698-783)
# ---------------------------------------------------------------------------

class TestIdempotencyCache:
    def test_has_returns_false_for_new_key(self):
        cache = IdempotencyCache()
        assert cache.has("key1") is False

    def test_set_and_has(self):
        cache = IdempotencyCache()
        cache.set("key1", "value1")
        assert cache.has("key1") is True

    def test_get_existing_key(self):
        cache = IdempotencyCache()
        cache.set("key1", {"data": 42})
        assert cache.get("key1") == {"data": 42}

    def test_get_nonexistent_returns_none(self):
        cache = IdempotencyCache()
        assert cache.get("missing") is None

    def test_size(self):
        cache = IdempotencyCache()
        assert cache.size() == 0
        cache.set("k1", "v1")
        cache.set("k2", "v2")
        assert cache.size() == 2

    def test_clear(self):
        cache = IdempotencyCache()
        cache.set("k1", "v1")
        cache.clear()
        assert cache.size() == 0
        assert cache.has("k1") is False

    def test_lru_eviction_when_full(self):
        cache = IdempotencyCache(max_size=2)
        cache.set("k1", "v1")
        cache.set("k2", "v2")
        cache.set("k3", "v3")  # should evict "k1"
        assert cache.size() == 2
        assert not cache.has("k1")
        assert cache.has("k2")
        assert cache.has("k3")

    def test_update_existing_key(self):
        cache = IdempotencyCache()
        cache.set("k1", "old")
        cache.set("k1", "new")
        assert cache.get("k1") == "new"
        assert cache.size() == 1

    def test_get_updates_lru_order(self):
        cache = IdempotencyCache(max_size=2)
        cache.set("k1", "v1")
        cache.set("k2", "v2")
        # Access k1 to make it recently used
        cache.get("k1")
        # Now add k3, which should evict k2 (oldest unused)
        cache.set("k3", "v3")
        assert cache.has("k1")
        assert cache.has("k3")
        assert not cache.has("k2")


# ---------------------------------------------------------------------------
# log_error / log_info / log_debug tests (lines 698-740)
# ---------------------------------------------------------------------------

class TestLogFunctions:
    def test_log_error_basic(self, caplog):
        with caplog.at_level(logging.ERROR, logger="collectors.utils"):
            log_error("Something went wrong")
        assert any("Something went wrong" in r.message for r in caplog.records)

    def test_log_error_with_exception(self, caplog):
        with caplog.at_level(logging.ERROR, logger="collectors.utils"):
            try:
                raise ValueError("bad value")
            except ValueError as e:
                log_error("Failed", error=e)

    def test_log_error_with_context(self, caplog):
        with caplog.at_level(logging.ERROR, logger="collectors.utils"):
            log_error("Failed", context={"url": "http://example.com", "code": 500})
        assert any("Context" in r.message for r in caplog.records)

    def test_log_info_basic(self, caplog):
        with caplog.at_level(logging.INFO, logger="collectors.utils"):
            log_info("Info message")
        assert any("Info message" in r.message for r in caplog.records)

    def test_log_info_with_context(self, caplog):
        with caplog.at_level(logging.INFO, logger="collectors.utils"):
            log_info("Info", context={"key": "value"})
        assert any("Context" in r.message for r in caplog.records)

    def test_log_debug_basic(self, caplog):
        with caplog.at_level(logging.DEBUG, logger="collectors.utils"):
            log_debug("Debug message")
        assert any("Debug message" in r.message for r in caplog.records)

    def test_log_debug_with_context(self, caplog):
        with caplog.at_level(logging.DEBUG, logger="collectors.utils"):
            log_debug("Debug", context={"k": "v"})


# ---------------------------------------------------------------------------
# format_user_agent tests (line 761)
# ---------------------------------------------------------------------------

class TestFormatUserAgent:
    def test_default_format(self):
        ua = format_user_agent()
        assert "information-bot" in ua
        assert "Mozilla/5.0" in ua

    def test_custom_params(self):
        ua = format_user_agent(bot_name="mybot", version="2.0", url="http://x.com")
        assert "mybot/2.0" in ua
        assert "http://x.com" in ua


# ---------------------------------------------------------------------------
# fetch_json (utils version) tests (lines 782-783)
# ---------------------------------------------------------------------------

class TestFetchJsonUtils:
    @patch("collectors.utils.urllib_get")
    def test_successful_fetch(self, mock_urllib_get):
        mock_urllib_get.return_value = b'{"id": 1}'
        result = fetch_json("http://example.com")
        assert result == {"id": 1}

    @patch("collectors.utils.urllib_get")
    def test_http_error_propagates(self, mock_urllib_get):
        mock_urllib_get.side_effect = HTTPRequestError("HTTP 404 error", url="http://x.com")
        with pytest.raises(HTTPRequestError):
            fetch_json("http://example.com")

    @patch("collectors.utils.urllib_get")
    def test_invalid_json_raises_serialization_error(self, mock_urllib_get):
        mock_urllib_get.return_value = b"not json{{{"
        with pytest.raises(SerializationError):
            fetch_json("http://example.com")


# ---------------------------------------------------------------------------
# get_requests_session tests
# ---------------------------------------------------------------------------

class TestGetRequestsSession:
    def test_returns_session(self):
        session = get_requests_session()
        assert isinstance(session, requests.Session)

    def test_custom_params(self):
        session = get_requests_session(max_retries=5, backoff_factor=1.0)
        assert isinstance(session, requests.Session)

    def test_custom_status_forcelist(self):
        session = get_requests_session(status_forcelist=[503, 504])
        assert isinstance(session, requests.Session)

"""
Targeted tests to improve coverage for collectors modules.
Covers: collectors/utils.py, collectors/dlq.py, collectors/validation.py
"""

import json
import logging
import tempfile
import time
from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum
from pathlib import Path
from typing import Optional
from unittest.mock import MagicMock, patch

import pytest
import requests

from collectors.utils import (
    CollectorError,
    HTTPRequestError,
    IdempotencyCache,
    RetryExhaustedError,
    SerializationError,
    configure_logging,
    execute_with_retry,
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
from collectors.dlq import (
    DLQError,
    DLQItem,
    FileDLQ,
    InMemoryDLQ,
)
from collectors.validation import (
    SchemaValidator,
    ValidationError,
    validate_data,
    get_schema,
    COMMON_SCHEMAS,
)


# ===== collectors/utils.py tests =====

class TestConfigureLogging:
    def test_with_log_file(self, tmp_path):
        log_file = str(tmp_path / "test.log")
        configure_logging(level=logging.DEBUG, log_file=log_file)

    def test_with_custom_format(self):
        configure_logging(format_string="%(levelname)s: %(message)s")


class TestGetRequestsSession:
    def test_default_session(self):
        session = get_requests_session()
        assert session is not None

    def test_custom_params(self):
        session = get_requests_session(
            max_retries=1,
            backoff_factor=0.1,
            status_forcelist=[500],
            pool_connections=2,
            pool_maxsize=2,
        )
        assert session is not None


class TestHttpGet:
    def test_successful_get(self):
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.raise_for_status = MagicMock()
        with patch("collectors.utils.get_requests_session") as mock_session_factory:
            mock_session = MagicMock()
            mock_session.get.return_value = mock_response
            mock_session_factory.return_value = mock_session
            response = http_get("http://example.com")
            assert response.status_code == 200

    def test_http_error_raises(self):
        mock_response = MagicMock()
        mock_response.status_code = 404
        mock_response.text = "Not found"
        mock_response.raise_for_status.side_effect = requests.exceptions.HTTPError()
        with patch("collectors.utils.get_requests_session") as mock_session_factory:
            mock_session = MagicMock()
            mock_session.get.return_value = mock_response
            mock_session_factory.return_value = mock_session
            with pytest.raises(HTTPRequestError) as exc_info:
                http_get("http://example.com/notfound")
            assert exc_info.value.status_code == 404

    def test_timeout_raises(self):
        with patch("collectors.utils.get_requests_session") as mock_session_factory:
            mock_session = MagicMock()
            mock_session.get.side_effect = requests.exceptions.Timeout()
            mock_session_factory.return_value = mock_session
            with pytest.raises(HTTPRequestError):
                http_get("http://example.com")

    def test_connection_error_raises(self):
        with patch("collectors.utils.get_requests_session") as mock_session_factory:
            mock_session = MagicMock()
            mock_session.get.side_effect = requests.exceptions.ConnectionError()
            mock_session_factory.return_value = mock_session
            with pytest.raises(HTTPRequestError):
                http_get("http://example.com")

    def test_request_exception_raises(self):
        with patch("collectors.utils.get_requests_session") as mock_session_factory:
            mock_session = MagicMock()
            mock_session.get.side_effect = requests.exceptions.RequestException("fail")
            mock_session_factory.return_value = mock_session
            with pytest.raises(HTTPRequestError):
                http_get("http://example.com")

    def test_with_existing_session(self):
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.raise_for_status = MagicMock()
        mock_session = MagicMock()
        mock_session.get.return_value = mock_response
        response = http_get("http://example.com", session=mock_session)
        assert response.status_code == 200

    def test_no_raise_for_status(self):
        mock_response = MagicMock()
        mock_response.status_code = 404
        mock_session = MagicMock()
        mock_session.get.return_value = mock_response
        response = http_get("http://example.com", session=mock_session, raise_for_status=False)
        assert response.status_code == 404


class TestHttpPost:
    def test_successful_post(self):
        mock_response = MagicMock()
        mock_response.status_code = 201
        mock_response.raise_for_status = MagicMock()
        with patch("collectors.utils.get_requests_session") as mock_session_factory:
            mock_session = MagicMock()
            mock_session.post.return_value = mock_response
            mock_session_factory.return_value = mock_session
            response = http_post("http://example.com/api", json_data={"key": "val"})
            assert response.status_code == 201

    def test_post_http_error(self):
        mock_response = MagicMock()
        mock_response.status_code = 500
        mock_response.text = "Server error"
        mock_response.raise_for_status.side_effect = requests.exceptions.HTTPError()
        with patch("collectors.utils.get_requests_session") as mock_session_factory:
            mock_session = MagicMock()
            mock_session.post.return_value = mock_response
            mock_session_factory.return_value = mock_session
            with pytest.raises(HTTPRequestError):
                http_post("http://example.com/api")

    def test_post_timeout(self):
        with patch("collectors.utils.get_requests_session") as mock_session_factory:
            mock_session = MagicMock()
            mock_session.post.side_effect = requests.exceptions.Timeout()
            mock_session_factory.return_value = mock_session
            with pytest.raises(HTTPRequestError):
                http_post("http://example.com/api")

    def test_post_connection_error(self):
        with patch("collectors.utils.get_requests_session") as mock_session_factory:
            mock_session = MagicMock()
            mock_session.post.side_effect = requests.exceptions.ConnectionError()
            mock_session_factory.return_value = mock_session
            with pytest.raises(HTTPRequestError):
                http_post("http://example.com/api")

    def test_post_request_exception(self):
        with patch("collectors.utils.get_requests_session") as mock_session_factory:
            mock_session = MagicMock()
            mock_session.post.side_effect = requests.exceptions.RequestException("fail")
            mock_session_factory.return_value = mock_session
            with pytest.raises(HTTPRequestError):
                http_post("http://example.com/api")

    def test_post_with_data(self):
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.raise_for_status = MagicMock()
        mock_session = MagicMock()
        mock_session.post.return_value = mock_response
        response = http_post("http://example.com/api", data="raw body", session=mock_session)
        assert response.status_code == 200

    def test_post_no_raise_for_status(self):
        mock_response = MagicMock()
        mock_response.status_code = 422
        mock_session = MagicMock()
        mock_session.post.return_value = mock_response
        response = http_post("http://example.com/api", session=mock_session, raise_for_status=False)
        assert response.status_code == 422

    def test_post_with_existing_user_agent(self):
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.raise_for_status = MagicMock()
        mock_session = MagicMock()
        mock_session.post.return_value = mock_response
        response = http_post(
            "http://example.com/api",
            headers={"User-Agent": "custom-agent"},
            session=mock_session
        )
        assert response.status_code == 200


class TestUrllibGet:
    def test_successful_urllib_get(self):
        with patch("collectors.utils.urlopen") as mock_urlopen:
            mock_cm = MagicMock()
            mock_cm.__enter__ = MagicMock(return_value=mock_cm)
            mock_cm.__exit__ = MagicMock(return_value=False)
            mock_cm.read.return_value = b'{"key": "value"}'
            mock_urlopen.return_value = mock_cm
            result = urllib_get("http://example.com")
            assert result == b'{"key": "value"}'

    def test_urllib_http_error(self):
        from urllib.error import HTTPError
        with patch("collectors.utils.urlopen") as mock_urlopen:
            mock_urlopen.side_effect = HTTPError(
                url="http://example.com", code=404, msg="Not Found",
                hdrs=None, fp=None
            )
            with pytest.raises(HTTPRequestError) as exc_info:
                urllib_get("http://example.com")
            assert exc_info.value.status_code == 404

    def test_urllib_url_error(self):
        from urllib.error import URLError
        with patch("collectors.utils.urlopen") as mock_urlopen:
            mock_urlopen.side_effect = URLError("connection refused")
            with pytest.raises(HTTPRequestError):
                urllib_get("http://example.com")

    def test_urllib_generic_error(self):
        with patch("collectors.utils.urlopen") as mock_urlopen:
            mock_urlopen.side_effect = Exception("unexpected error")
            with pytest.raises(HTTPRequestError):
                urllib_get("http://example.com")

    def test_urllib_with_headers(self):
        with patch("collectors.utils.urlopen") as mock_urlopen:
            mock_cm = MagicMock()
            mock_cm.__enter__ = MagicMock(return_value=mock_cm)
            mock_cm.__exit__ = MagicMock(return_value=False)
            mock_cm.read.return_value = b'data'
            mock_urlopen.return_value = mock_cm
            result = urllib_get("http://example.com", headers={"User-Agent": "custom"})
            assert result == b'data'


class TestRetryWithBackoff:
    def test_successful_first_try(self):
        @retry_with_backoff(max_retries=2, backoff_factor=0.01)
        def succeed():
            return "ok"
        assert succeed() == "ok"

    def test_retry_then_succeed(self):
        call_count = [0]

        @retry_with_backoff(max_retries=3, backoff_factor=0.01)
        def fail_twice():
            call_count[0] += 1
            if call_count[0] < 3:
                raise ValueError("fail")
            return "success"

        result = fail_twice()
        assert result == "success"
        assert call_count[0] == 3

    def test_retry_exhausted(self):
        @retry_with_backoff(max_retries=2, backoff_factor=0.01)
        def always_fail():
            raise ValueError("always fails")

        with pytest.raises(RetryExhaustedError):
            always_fail()

    def test_on_retry_callback(self):
        retries = []

        def on_retry(exc, attempt):
            retries.append(attempt)

        @retry_with_backoff(max_retries=2, backoff_factor=0.01, on_retry=on_retry)
        def fail():
            raise ValueError("fail")

        with pytest.raises(RetryExhaustedError):
            fail()

        assert len(retries) == 2


class TestExecuteWithRetry:
    def test_successful_execution(self):
        def succeed():
            return 42

        result = execute_with_retry(succeed, max_retries=2, backoff_factor=0.01)
        assert result == 42

    def test_retry_exhausted(self):
        def always_fail():
            raise requests.exceptions.ConnectionError("fail")

        with pytest.raises(RetryExhaustedError):
            execute_with_retry(
                always_fail,
                max_retries=2,
                backoff_factor=0.01,
                exceptions=(requests.exceptions.ConnectionError,),
            )


class TestSafeJsonLoads:
    def test_valid_json_string(self):
        result = safe_json_loads('{"key": "value"}')
        assert result == {"key": "value"}

    def test_valid_json_bytes(self):
        result = safe_json_loads(b'{"key": "value"}')
        assert result == {"key": "value"}

    def test_invalid_json_returns_default(self):
        result = safe_json_loads("not json", default={})
        assert result == {}

    def test_invalid_json_raises(self):
        with pytest.raises(SerializationError):
            safe_json_loads("not json", raise_on_error=True)

    def test_invalid_bytes_returns_default(self):
        result = safe_json_loads(b'\xff\xfe', default=None)
        assert result is None


class TestSafeJsonDumps:
    def test_basic_dict(self):
        result = safe_json_dumps({"key": "value"})
        assert result == '{"key": "value"}'

    def test_with_datetime(self):
        dt = datetime(2024, 1, 15, 12, 0, 0)
        result = safe_json_dumps({"ts": dt})
        assert "2024-01-15" in result

    def test_with_date(self):
        d = date(2024, 1, 15)
        result = safe_json_dumps({"d": d})
        assert "2024-01-15" in result

    def test_with_enum(self):
        class Color(Enum):
            RED = "red"

        result = safe_json_dumps({"color": Color.RED})
        assert "red" in result

    def test_with_dataclass(self):
        @dataclass
        class Point:
            x: int
            y: int

        result = safe_json_dumps({"p": Point(1, 2)})
        assert result is not None

    def test_unserializable_returns_default(self):
        result = safe_json_dumps(object(), default="fallback")
        assert result == "fallback"

    def test_unserializable_raises(self):
        with pytest.raises(SerializationError):
            safe_json_dumps(object(), raise_on_error=True)

    def test_with_indent(self):
        result = safe_json_dumps({"key": "val"}, indent=2)
        assert "\n" in result


class TestGenerateIdempotencyKey:
    def test_same_args_same_key(self):
        key1 = generate_idempotency_key("url", limit=10)
        key2 = generate_idempotency_key("url", limit=10)
        assert key1 == key2

    def test_different_args_different_key(self):
        key1 = generate_idempotency_key("url1")
        key2 = generate_idempotency_key("url2")
        assert key1 != key2

    def test_returns_string(self):
        key = generate_idempotency_key("test")
        assert isinstance(key, str)
        assert len(key) == 64  # SHA-256 hex


class TestIdempotencyCache:
    def test_set_and_get(self):
        cache = IdempotencyCache()
        cache.set("key1", "value1")
        assert cache.get("key1") == "value1"

    def test_has(self):
        cache = IdempotencyCache()
        assert not cache.has("missing")
        cache.set("present", 42)
        assert cache.has("present")

    def test_get_missing_returns_none(self):
        cache = IdempotencyCache()
        assert cache.get("missing") is None

    def test_lru_eviction(self):
        cache = IdempotencyCache(max_size=3)
        cache.set("a", 1)
        cache.set("b", 2)
        cache.set("c", 3)
        cache.set("d", 4)  # Should evict "a"
        assert not cache.has("a")
        assert cache.has("d")

    def test_update_existing_key(self):
        cache = IdempotencyCache()
        cache.set("key", "old")
        cache.set("key", "new")
        assert cache.get("key") == "new"

    def test_clear(self):
        cache = IdempotencyCache()
        cache.set("k1", 1)
        cache.set("k2", 2)
        cache.clear()
        assert cache.size() == 0

    def test_size(self):
        cache = IdempotencyCache()
        assert cache.size() == 0
        cache.set("k", "v")
        assert cache.size() == 1

    def test_get_updates_access_order(self):
        cache = IdempotencyCache(max_size=3)
        cache.set("a", 1)
        cache.set("b", 2)
        cache.set("c", 3)
        cache.get("a")  # Access "a" to make it most recently used
        cache.set("d", 4)  # Should evict "b" (oldest not recently accessed)
        assert cache.has("a")
        assert not cache.has("b")


class TestLogFunctions:
    def test_log_error_with_context(self):
        log_error("Test error", context={"key": "value"})

    def test_log_error_with_exception(self):
        try:
            raise ValueError("test")
        except ValueError as e:
            log_error("Error occurred", error=e)

    def test_log_error_with_exception_and_context(self):
        try:
            raise RuntimeError("runtime")
        except RuntimeError as e:
            log_error("Error", error=e, context={"module": "test"})

    def test_log_info_with_context(self):
        log_info("Info message", context={"key": "value"})

    def test_log_info_no_context(self):
        log_info("Simple info message")

    def test_log_debug_with_context(self):
        log_debug("Debug message", context={"detail": "something"})

    def test_log_debug_no_context(self):
        log_debug("Simple debug message")

    def test_log_error_custom_level(self):
        log_error("Warning level error", level=logging.WARNING)


class TestFormatUserAgent:
    def test_default_format(self):
        ua = format_user_agent()
        assert "information-bot" in ua
        assert "Mozilla/5.0" in ua

    def test_custom_format(self):
        ua = format_user_agent(bot_name="my-bot", version="2.0")
        assert "my-bot/2.0" in ua


# ===== collectors/dlq.py tests =====

class TestFileDLQ:
    def test_send_and_get(self, tmp_path):
        dlq = FileDLQ(str(tmp_path))
        item_id = dlq.send(
            data={"id": 1, "title": "Test"},
            reason="Validation failed",
            error_type="ValidationError",
            source="TestCollector",
        )
        assert item_id is not None

        item = dlq.get(item_id)
        assert item is not None
        assert item.data == {"id": 1, "title": "Test"}
        assert item.reason == "Validation failed"

    def test_get_missing_item(self, tmp_path):
        dlq = FileDLQ(str(tmp_path))
        result = dlq.get("nonexistent-id")
        assert result is None

    def test_list_items(self, tmp_path):
        dlq = FileDLQ(str(tmp_path))
        dlq.send(data={"id": 1}, reason="fail", source="CollectorA")
        dlq.send(data={"id": 2}, reason="fail", source="CollectorB")

        items = dlq.list_items()
        assert len(items) == 2

    def test_list_items_with_source_filter(self, tmp_path):
        dlq = FileDLQ(str(tmp_path))
        dlq.send(data={"id": 1}, reason="fail", error_type="TypeA", source="CollectorA")
        dlq.send(data={"id": 2}, reason="fail", error_type="TypeA", source="CollectorB")

        items = dlq.list_items(source="CollectorA")
        assert len(items) == 1
        assert items[0].source == "CollectorA"

    def test_list_items_with_error_type_filter(self, tmp_path):
        dlq = FileDLQ(str(tmp_path))
        dlq.send(data={"id": 1}, reason="fail", error_type="TypeError")
        dlq.send(data={"id": 2}, reason="fail", error_type="ValueError")

        items = dlq.list_items(error_type="TypeError")
        assert len(items) == 1

    def test_list_items_with_limit(self, tmp_path):
        dlq = FileDLQ(str(tmp_path))
        for i in range(5):
            dlq.send(data={"id": i}, reason="fail")

        items = dlq.list_items(limit=3)
        assert len(items) == 3

    def test_remove_item(self, tmp_path):
        dlq = FileDLQ(str(tmp_path))
        item_id = dlq.send(data={"id": 1}, reason="fail")

        result = dlq.remove(item_id)
        assert result is True
        assert dlq.get(item_id) is None

    def test_remove_nonexistent_item(self, tmp_path):
        dlq = FileDLQ(str(tmp_path))
        result = dlq.remove("nonexistent-id")
        assert result is False

    def test_retry_increments_count(self, tmp_path):
        dlq = FileDLQ(str(tmp_path))
        item_id = dlq.send(data={"id": 1}, reason="fail", max_retries=3)

        data = dlq.retry(item_id)
        assert data == {"id": 1}

        item = dlq.get(item_id)
        assert item.retry_count == 1

    def test_retry_nonexistent_item(self, tmp_path):
        dlq = FileDLQ(str(tmp_path))
        result = dlq.retry("nonexistent-id")
        assert result is None

    def test_retry_max_retries_exceeded(self, tmp_path):
        dlq = FileDLQ(str(tmp_path))
        item_id = dlq.send(data={"id": 1}, reason="fail", max_retries=1)

        dlq.retry(item_id)  # retry_count = 1, max_retries = 1
        result = dlq.retry(item_id)  # Should exceed and remove
        assert result is None

    def test_clear_all(self, tmp_path):
        dlq = FileDLQ(str(tmp_path))
        for i in range(3):
            dlq.send(data={"id": i}, reason="fail")

        count = dlq.clear()
        assert count == 3
        assert dlq.size() == 0

    def test_clear_older_than(self, tmp_path):
        dlq = FileDLQ(str(tmp_path))
        item_id = dlq.send(data={"id": 1}, reason="fail")

        count = dlq.clear(older_than_days=0)
        assert count >= 0

    def test_size(self, tmp_path):
        dlq = FileDLQ(str(tmp_path))
        assert dlq.size() == 0
        dlq.send(data={"id": 1}, reason="fail")
        assert dlq.size() == 1

    def test_get_stats(self, tmp_path):
        dlq = FileDLQ(str(tmp_path))
        dlq.send(data={"id": 1}, reason="fail", error_type="TypeError", source="Col1")
        dlq.send(data={"id": 2}, reason="fail", error_type="ValueError", source="Col1")

        stats = dlq.get_stats()
        assert "total_items" in stats
        assert stats["total_items"] == 2

    def test_directory_not_exist_raises(self, tmp_path):
        nonexistent = str(tmp_path / "nonexistent")
        with pytest.raises(DLQError):
            FileDLQ(nonexistent, auto_create=False)

    def test_auto_create_directory(self, tmp_path):
        new_dir = str(tmp_path / "new_dlq")
        dlq = FileDLQ(new_dir, auto_create=True)
        assert Path(new_dir).exists()

    def test_send_with_metadata(self, tmp_path):
        dlq = FileDLQ(str(tmp_path))
        item_id = dlq.send(
            data={"id": 1},
            reason="fail",
            metadata={"collector_version": "1.0"},
        )
        item = dlq.get(item_id)
        assert item.metadata == {"collector_version": "1.0"}

    def test_get_with_corrupted_file(self, tmp_path):
        dlq = FileDLQ(str(tmp_path))
        corrupt_file = tmp_path / "corrupt-id.json"
        corrupt_file.write_text("not valid json")

        result = dlq.get("corrupt-id")
        assert result is None

    def test_list_items_skips_corrupted(self, tmp_path):
        dlq = FileDLQ(str(tmp_path))
        dlq.send(data={"id": 1}, reason="fail")
        corrupt_file = tmp_path / "bad.json"
        corrupt_file.write_text("not json")

        items = dlq.list_items()
        assert len(items) == 1


class TestInMemoryDLQAdditional:
    def test_retry_max_retries_exceeded(self):
        dlq = InMemoryDLQ()
        item_id = dlq.send(data={"id": 1}, reason="fail", max_retries=1)
        dlq.retry(item_id)  # retry_count = 1 = max_retries
        result = dlq.retry(item_id)  # Should return None and remove
        assert result is None

    def test_retry_nonexistent(self):
        dlq = InMemoryDLQ()
        result = dlq.retry("nonexistent")
        assert result is None

    def test_get_stats(self):
        dlq = InMemoryDLQ()
        dlq.send(data={"id": 1}, reason="fail", error_type="TypeError", source="Col1")
        stats = dlq.get_stats()
        assert stats["total_items"] == 1

    def test_clear_with_age_filter(self):
        dlq = InMemoryDLQ()
        dlq.send(data={"id": 1}, reason="fail")
        count = dlq.clear(older_than_days=0)
        assert count >= 0


# ===== collectors/validation.py tests =====

class TestSchemaValidatorNonStrict:
    def test_non_strict_invalid_does_not_raise(self):
        schema = {
            "type": "object",
            "required": ["title"],
            "properties": {"title": {"type": "string"}},
        }
        validator = SchemaValidator(schema, strict=False)
        result = validator.validate({"no_title": "value"})
        assert result is False

    def test_non_strict_list_validation(self):
        schema = {
            "type": "object",
            "required": ["title"],
            "properties": {"title": {"type": "string"}},
        }
        validator = SchemaValidator(schema, strict=False)
        data = [
            {"title": "valid"},
            {"no_title": "invalid"},
        ]
        result = validator.validate(data)
        assert result is False

    def test_strict_list_validation_raises(self):
        schema = {
            "type": "object",
            "required": ["title"],
            "properties": {"title": {"type": "string"}},
        }
        validator = SchemaValidator(schema, strict=True)
        data = [
            {"title": "valid"},
            {"no_title": "invalid"},
        ]
        with pytest.raises(ValidationError):
            validator.validate(data)

    def test_list_with_many_errors(self):
        schema = {
            "type": "object",
            "required": ["title"],
            "properties": {"title": {"type": "string"}},
        }
        validator = SchemaValidator(schema, strict=True)
        data = [{"no_title": i} for i in range(10)]
        with pytest.raises(ValidationError) as exc_info:
            validator.validate(data)
        assert "more errors" in str(exc_info.value)

    def test_non_strict_valid_list(self):
        schema = {
            "type": "object",
            "required": ["title"],
            "properties": {"title": {"type": "string"}},
        }
        validator = SchemaValidator(schema, strict=False)
        data = [{"title": "a"}, {"title": "b"}]
        result = validator.validate(data)
        assert result is True


class TestValidateDataFunction:
    def test_validate_data_valid(self):
        schema = {
            "type": "object",
            "required": ["title"],
            "properties": {"title": {"type": "string"}},
        }
        result = validate_data({"title": "test"}, schema)
        assert result is True

    def test_validate_data_invalid(self):
        schema = {
            "type": "object",
            "required": ["title"],
            "properties": {"title": {"type": "string"}},
        }
        with pytest.raises(ValidationError):
            validate_data({"no_title": "test"}, schema)


class TestGetSchema:
    def test_get_existing_schema(self):
        schema = get_schema("rss_item")
        assert schema is not None

    def test_get_nonexistent_schema(self):
        schema = get_schema("nonexistent_schema_xyz")
        assert schema is None

    def test_all_common_schemas_accessible(self):
        for name in COMMON_SCHEMAS:
            schema = get_schema(name)
            assert schema is not None


class TestValidationErrorAttributes:
    def test_error_has_errors_list(self):
        err = ValidationError("test", errors=["err1", "err2"])
        assert err.errors == ["err1", "err2"]

    def test_error_has_failed_item(self):
        err = ValidationError("test", failed_item={"key": "val"})
        assert err.failed_item == {"key": "val"}

    def test_error_default_errors_empty(self):
        err = ValidationError("test")
        assert err.errors == []

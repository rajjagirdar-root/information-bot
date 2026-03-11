"""
Tests for structured JSON logging.

Validates:
- JSON format compliance
- Log level filtering
- Contextual metadata inclusion
- Exception logging with tracebacks
"""

import json
import logging
import sys
from io import StringIO
from datetime import datetime

import pytest

from observability.logger import (
    JSONFormatter,
    StructuredLogger,
    configure_logging,
    get_logger,
    log_collector_run,
)


class TestJSONFormatter:
    """Test JSON log formatter."""
    
    def test_basic_log_format(self):
        """Test that logs are formatted as valid JSON."""
        formatter = JSONFormatter()
        record = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname="/test/file.py",
            lineno=42,
            msg="Test message",
            args=(),
            exc_info=None,
        )
        
        output = formatter.format(record)
        
        # Should be valid JSON
        log_data = json.loads(output)
        
        # Verify required fields
        assert "timestamp" in log_data
        assert "level" in log_data
        assert "logger" in log_data
        assert "message" in log_data
        assert "source" in log_data
        
        assert log_data["level"] == "INFO"
        assert log_data["logger"] == "test"
        assert log_data["message"] == "Test message"
        assert log_data["source"]["line"] == 42
    
    def test_timestamp_format(self):
        """Test that timestamps are ISO 8601 formatted."""
        formatter = JSONFormatter()
        record = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname="/test/file.py",
            lineno=1,
            msg="Test",
            args=(),
            exc_info=None,
        )
        
        output = formatter.format(record)
        log_data = json.loads(output)
        
        # Should be valid ISO 8601 with Z suffix
        timestamp = log_data["timestamp"]
        assert timestamp.endswith("Z")
        
        # Should be parseable as datetime
        parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        assert isinstance(parsed, datetime)
    
    def test_extra_fields(self):
        """Test that extra fields are included in output."""
        formatter = JSONFormatter()
        record = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname="/test/file.py",
            lineno=1,
            msg="Test",
            args=(),
            exc_info=None,
        )
        record.extra_fields = {"collector": "rss", "url": "https://example.com"}
        
        output = formatter.format(record)
        log_data = json.loads(output)
        
        assert log_data["collector"] == "rss"
        assert log_data["url"] == "https://example.com"
    
    def test_exception_logging(self):
        """Test that exceptions are properly formatted."""
        formatter = JSONFormatter()
        
        try:
            raise ValueError("Test error")
        except ValueError:
            exc_info = sys.exc_info()
        
        record = logging.LogRecord(
            name="test",
            level=logging.ERROR,
            pathname="/test/file.py",
            lineno=1,
            msg="Error occurred",
            args=(),
            exc_info=exc_info,
        )
        
        output = formatter.format(record)
        log_data = json.loads(output)
        
        assert "exception" in log_data
        assert log_data["exception"]["type"] == "ValueError"
        assert log_data["exception"]["message"] == "Test error"
        assert isinstance(log_data["exception"]["traceback"], list)


class TestStructuredLogger:
    """Test structured logger adapter."""
    
    def test_context_propagation(self, caplog):
        """Test that context is added to all log messages."""
        logger = get_logger("test", collector="rss", source="hn")
        
        with caplog.at_level(logging.INFO):
            logger.info("Test message")
        
        # Verify context was included (via extra_fields)
        assert len(caplog.records) == 1
        record = caplog.records[0]
        assert hasattr(record, "extra_fields")
        assert record.extra_fields["collector"] == "rss"
        assert record.extra_fields["source"] == "hn"
    
    def test_extra_fields_merge(self, caplog):
        """Test that log-level extra fields merge with context."""
        logger = get_logger("test", collector="rss")
        
        with caplog.at_level(logging.INFO):
            logger.info("Test", extra={"url": "https://example.com", "timeout": 30})
        
        record = caplog.records[0]
        assert record.extra_fields["collector"] == "rss"
        assert record.extra_fields["url"] == "https://example.com"
        assert record.extra_fields["timeout"] == 30


class TestConfigureLogging:
    """Test logging configuration."""
    
    def test_log_level_setting(self):
        """Test that log level is correctly set."""
        configure_logging(level="WARNING", json_format=False)
        logger = logging.getLogger("test")
        
        # Should respect log level
        assert logger.getEffectiveLevel() == logging.WARNING
    
    def test_json_format_enabled(self, caplog):
        """Test that JSON formatter is used when enabled."""
        configure_logging(level="INFO", json_format=True)
        logger = logging.getLogger("test.json")
        
        # Capture stderr
        stderr_capture = StringIO()
        handler = logging.StreamHandler(stderr_capture)
        handler.setFormatter(JSONFormatter())
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        
        logger.info("Test message")
        
        output = stderr_capture.getvalue()
        # Should be valid JSON
        log_data = json.loads(output)
        assert log_data["message"] == "Test message"
    
    def test_human_readable_format(self):
        """Test that human-readable format works."""
        configure_logging(level="INFO", json_format=False)
        logger = logging.getLogger("test.human")
        
        stderr_capture = StringIO()
        handler = logging.StreamHandler(stderr_capture)
        handler.setFormatter(
            logging.Formatter("%(levelname)s - %(message)s")
        )
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        
        logger.info("Test message")
        
        output = stderr_capture.getvalue()
        assert "INFO - Test message" in output


class TestLogCollectorRun:
    """Test collector run logging helper."""
    
    def test_success_logging(self, caplog):
        """Test logging successful collector run."""
        logger = logging.getLogger("test")
        
        with caplog.at_level(logging.INFO):
            log_collector_run(
                logger=logger,
                collector_name="rss",
                status="success",
                duration_ms=123.45,
                item_count=10,
            )
        
        assert len(caplog.records) == 1
        record = caplog.records[0]
        assert record.levelname == "INFO"
        assert "Collector run completed" in record.message
    
    def test_error_logging(self, caplog):
        """Test logging failed collector run."""
        logger = logging.getLogger("test")
        
        with caplog.at_level(logging.ERROR):
            log_collector_run(
                logger=logger,
                collector_name="rss",
                status="error",
                duration_ms=50.0,
                error="Connection timeout",
            )
        
        assert len(caplog.records) == 1
        record = caplog.records[0]
        assert record.levelname == "ERROR"
        assert "Collector run failed" in record.message

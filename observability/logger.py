"""
Structured JSON Logging

Provides consistent, structured JSON logging across the application.
All log entries include contextual metadata and are machine-parsable.
"""

import json
import logging
import sys
import traceback
from datetime import datetime, timezone
from typing import Any, Dict, Optional
from pathlib import Path


class JSONFormatter(logging.Formatter):
    """
    Custom formatter that outputs logs as JSON.
    
    Each log entry includes:
    - timestamp: ISO 8601 formatted timestamp
    - level: Log level (INFO, WARNING, ERROR, etc.)
    - logger: Logger name (module path)
    - message: The log message
    - extra: Any additional context provided
    - exc_info: Exception details if present
    """
    
    def format(self, record: logging.LogRecord) -> str:
        """Format log record as JSON string."""
        log_data: Dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f") + "Z",
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        
        # Add extra fields (provided via extra={} in log calls)
        if hasattr(record, "extra_fields"):
            log_data.update(record.extra_fields)
        
        # Add exception info if present
        if record.exc_info:
            log_data["exception"] = {
                "type": record.exc_info[0].__name__ if record.exc_info[0] else None,
                "message": str(record.exc_info[1]) if record.exc_info[1] else None,
                "traceback": traceback.format_exception(*record.exc_info),
            }
        
        # Add source location
        log_data["source"] = {
            "file": record.pathname,
            "line": record.lineno,
            "function": record.funcName,
        }
        
        return json.dumps(log_data)


class StructuredLogger(logging.LoggerAdapter):
    """
    Logger adapter that adds structured context to all log messages.
    
    Usage:
        logger = get_logger(__name__, collector="RSSCollector", source="hn_feed")
        logger.info("Fetching feed", extra={"url": feed_url, "timeout": 30})
    """
    
    def process(self, msg: str, kwargs: Dict[str, Any]) -> tuple[str, Dict[str, Any]]:
        """Add context to log record."""
        # Merge logger context with log call extra fields
        extra_fields = {**self.extra, **kwargs.get("extra", {})}
        kwargs["extra"] = {"extra_fields": extra_fields}
        return msg, kwargs


def configure_logging(
    level: str = "INFO",
    log_file: Optional[str] = None,
    json_format: bool = True,
) -> None:
    """
    Configure application-wide logging.
    
    Args:
        level: Log level (DEBUG, INFO, WARNING, ERROR, CRITICAL)
        log_file: Optional file path for log output. If None, logs to stderr only.
        json_format: If True, use JSON formatter. If False, use human-readable format.
    
    Example:
        # Development: human-readable logs to stderr
        configure_logging(level="DEBUG", json_format=False)
        
        # Production: JSON logs to file and stderr
        configure_logging(level="INFO", log_file="logs/app.log", json_format=True)
    """
    # Remove existing handlers
    root_logger = logging.getLogger()
    for handler in root_logger.handlers[:]:
        root_logger.removeHandler(handler)
    
    # Set log level
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    root_logger.setLevel(numeric_level)
    
    # Create formatter
    if json_format:
        formatter = JSONFormatter()
    else:
        formatter = logging.Formatter(
            "%(asctime)s - %(name)s - %(levelname)s - %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S"
        )
    
    # Console handler (stderr)
    console_handler = logging.StreamHandler(sys.stderr)
    console_handler.setLevel(numeric_level)
    console_handler.setFormatter(formatter)
    root_logger.addHandler(console_handler)
    
    # File handler (if specified)
    if log_file:
        log_path = Path(log_file)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(log_file)
        file_handler.setLevel(numeric_level)
        file_handler.setFormatter(formatter)
        root_logger.addHandler(file_handler)


def get_logger(name: str, **context: Any) -> StructuredLogger:
    """
    Get a structured logger with optional context.
    
    Args:
        name: Logger name (typically __name__ of the module)
        **context: Key-value pairs to include in all log messages
    
    Returns:
        StructuredLogger instance with context
    
    Example:
        logger = get_logger(__name__, collector="RSSCollector", feed="hn")
        logger.info("Starting fetch", extra={"url": feed_url})
        # Output: {"timestamp": "...", "level": "INFO", "collector": "RSSCollector", 
        #          "feed": "hn", "message": "Starting fetch", "url": "..."}
    """
    base_logger = logging.getLogger(name)
    return StructuredLogger(base_logger, context)


def log_collector_run(
    logger: logging.Logger,
    collector_name: str,
    status: str,
    duration_ms: Optional[float] = None,
    item_count: Optional[int] = None,
    error: Optional[str] = None,
) -> None:
    """
    Log a standardized collector run event.
    
    Args:
        logger: Logger instance
        collector_name: Name of the collector
        status: Run status (success, error, timeout)
        duration_ms: Execution duration in milliseconds
        item_count: Number of items collected
        error: Error message if status is error
    """
    log_data = {
        "collector": collector_name,
        "status": status,
        "duration_ms": duration_ms,
        "item_count": item_count,
    }
    
    if status == "success":
        logger.info(f"Collector run completed", extra=log_data)
    elif status == "error":
        log_data["error"] = error
        logger.error(f"Collector run failed", extra=log_data)
    else:
        logger.warning(f"Collector run status: {status}", extra=log_data)

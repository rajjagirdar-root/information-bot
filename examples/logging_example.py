#!/usr/bin/env python3
"""
Logging Example

Demonstrates how to use structured JSON logging throughout the application.
"""

import sys
import time
from pathlib import Path

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from observability import configure_logging, get_logger, log_collector_run


def main():
    print("=" * 60)
    print("Structured Logging Example")
    print("=" * 60)
    
    # Configure logging (typically done once at application startup)
    configure_logging(
        level="INFO",
        json_format=True,  # Set to False for human-readable output
        log_file=None      # Set to "logs/app.log" to write to file
    )
    
    # Get a logger with context
    logger = get_logger(
        __name__,
        collector="ExampleCollector",
        environment="development"
    )
    
    print("\n1. Basic logging with context:")
    logger.info("Starting data collection")
    
    print("\n2. Logging with additional fields:")
    logger.info(
        "Fetching data from source",
        extra={
            "url": "https://example.com/api/data",
            "timeout": 30,
            "retry_count": 3
        }
    )
    
    print("\n3. Warning logging:")
    logger.warning(
        "Slow response detected",
        extra={"response_time_ms": 5000}
    )
    
    print("\n4. Error logging with exception:")
    try:
        # Simulate an error
        result = 10 / 0
    except Exception as e:
        logger.error(
            "Operation failed",
            extra={"operation": "divide", "values": [10, 0]},
            exc_info=True
        )
    
    print("\n5. Using log_collector_run helper:")
    log_collector_run(
        logger=logger,
        collector_name="ExampleCollector",
        status="success",
        duration_ms=123.45,
        item_count=42
    )
    
    print("\n6. Human-readable format example:")
    configure_logging(level="INFO", json_format=False)
    logger_human = get_logger(__name__, collector="HumanReadable")
    logger_human.info("This is easier to read during development")
    
    print("\n" + "=" * 60)
    print("✓ Example completed - check stderr for log output")
    print("=" * 60)


if __name__ == "__main__":
    main()

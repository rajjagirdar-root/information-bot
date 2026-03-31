"""
Base Collector Interface

Defines the standard contract for all data collectors in the information-bot system.
All collectors must inherit from BaseCollector and implement fetch() and parse() methods.

This ensures:
- Consistent error handling across all collectors
- Standardized JSON output format for the script runner
- Type safety and clear method signatures
- Proper logging and debugging capabilities

Example Usage:
    ```python
    from collectors.base import BaseCollector, CollectorResult
    
    class MyCollector(BaseCollector):
        def fetch(self) -> dict:
            # Fetch raw data from source
            response = requests.get("https://api.example.com/data")
            return response.json()
        
        def parse(self, raw_data: dict) -> list[dict]:
            # Transform raw data into standardized format
            return [{"id": item["id"], "name": item["name"]} 
                    for item in raw_data["items"]]
    
    if __name__ == "__main__":
        collector = MyCollector()
        collector.run()  # Outputs JSON to stdout
    ```

Output Format:
    The run() method outputs JSON to stdout in the following format:
    
    Success:
    {
        "status": "success",
        "collector": "MyCollector",
        "timestamp": "2024-01-15T10:30:45.123456",
        "count": 42,
        "data": [...],
        "metadata": {...}
    }
    
    Failure:
    {
        "status": "error",
        "collector": "MyCollector",
        "timestamp": "2024-01-15T10:30:45.123456",
        "error": "Failed to fetch data",
        "error_type": "RequestException",
        "traceback": "..."
    }
"""

import json
import logging
import sys
import traceback
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field, is_dataclass
from datetime import datetime, timezone
from typing import Any, Optional

logger = logging.getLogger(__name__)


@dataclass
class CollectorResult:
    """
    Standard output format for collector runs.
    
    This dataclass encapsulates the result of a collector execution,
    ensuring consistent JSON output across all collectors.
    
    Attributes:
        status: "success" or "error"
        collector: Name of the collector class
        timestamp: ISO 8601 timestamp of when the result was generated
        count: Number of items collected (None for errors)
        data: List of collected items (None for errors)
        metadata: Optional dict for collector-specific metadata
        error: Error message (None for success)
        error_type: Type of exception that occurred (None for success)
        traceback: Full traceback of the error (None for success)
    """
    status: str
    collector: str
    timestamp: str
    count: Optional[int] = None
    data: Optional[list[dict]] = None
    metadata: Optional[dict] = None
    error: Optional[str] = None
    error_type: Optional[str] = None
    traceback: Optional[str] = None
    
    def to_json(self) -> str:
        """Serialize result to JSON string."""
        return json.dumps(asdict(self), indent=2, default=str)


class CollectorError(Exception):
    """Base exception for collector-related errors."""
    pass


class FetchError(CollectorError):
    """Raised when data fetching fails (network, API, etc.)."""
    pass


class ParseError(CollectorError):
    """Raised when data parsing/transformation fails."""
    pass


class BaseCollector(ABC):
    """
    Abstract base class for all data collectors.
    
    Subclasses must implement:
    - fetch(): Retrieve raw data from the source
    - parse(): Transform raw data into standardized format
    
    The run() method orchestrates the fetch -> parse -> output pipeline
    and handles all error cases, outputting JSON to stdout for the script runner.
    
    Attributes:
        name: Human-readable name for this collector (defaults to class name)
        timeout: Maximum execution time in seconds (default: 60)
        metadata: Optional dict for collector-specific configuration/metadata
        max_retries: Maximum number of retry attempts for failed fetches
        backoff_factor: Exponential backoff factor for retries
        enable_idempotency: If True, uses idempotency cache to prevent duplicate processing
    """
    
    def __init__(
        self,
        name: Optional[str] = None,
        timeout: int = 60,
        metadata: Optional[dict] = None,
        max_retries: int = 3,
        backoff_factor: float = 0.5,
        enable_idempotency: bool = True
    ):
        """
        Initialize the base collector.
        
        Args:
            name: Optional custom name (defaults to class name)
            timeout: Maximum execution time in seconds
            metadata: Optional metadata dict to include in output
            max_retries: Maximum number of retry attempts for failed fetches
            backoff_factor: Exponential backoff factor for retries
            enable_idempotency: If True, uses idempotency cache to prevent duplicates
        """
        self.name = name or self.__class__.__name__
        self.timeout = timeout
        self.metadata = metadata or {}
        self.max_retries = max_retries
        self.backoff_factor = backoff_factor
        self.enable_idempotency = enable_idempotency
        self._idempotency_cache: dict[str, CollectorResult] = {}
    
    @abstractmethod
    def fetch(self) -> Any:
        """
        Fetch raw data from the source.
        
        This method should handle all network requests, API calls, or other
        data retrieval operations. It should return the raw data in whatever
        format is natural for the source (dict, string, bytes, etc.).
        
        Raises:
            FetchError: If data retrieval fails
            
        Returns:
            Raw data from the source (any type - will be passed to parse())
        """
        pass
    
    @abstractmethod
    def parse(self, raw_data: Any) -> list[dict]:
        """
        Parse and transform raw data into standardized format.
        
        This method receives the output of fetch() and should transform it
        into a list of dictionaries. Each dictionary represents one collected item.
        
        The structure of each dict is collector-specific, but should be
        consistent within a collector and suitable for JSON serialization.
        
        Args:
            raw_data: The raw data returned by fetch()
            
        Raises:
            ParseError: If parsing/transformation fails
            
        Returns:
            List of dictionaries, each representing one collected item
        """
        pass
    
    def _generate_idempotency_key(self) -> str:
        """
        Generate an idempotency key for this collector run.
        
        Override this method to customize the idempotency key generation.
        By default, it uses the collector name and metadata.
        
        Returns:
            Idempotency key as a string.
        """
        import hashlib
        key_data = f"{self.name}:{json.dumps(self.metadata, sort_keys=True)}"
        return hashlib.sha256(key_data.encode('utf-8')).hexdigest()
    
    def run(self) -> CollectorResult:
        """
        Execute the full collection pipeline: fetch -> parse -> output.
        
        This method:
        1. Checks idempotency cache if enabled
        2. Calls fetch() with retry logic
        3. Calls parse() to transform the data
        4. Wraps the result in a CollectorResult
        5. Caches result if idempotency is enabled
        6. Outputs JSON to stdout (for script runner to capture)
        7. Handles all errors and outputs error details as JSON
        
        This method should not be overridden in most cases. Override
        fetch() and parse() instead.
        
        Returns:
            CollectorResult object (also printed to stdout as JSON)
        """
        timestamp = datetime.now(timezone.utc).isoformat()
        
        # Check idempotency cache
        if self.enable_idempotency:
            cache_key = self._generate_idempotency_key()
            if cache_key in self._idempotency_cache:
                cached_result = self._idempotency_cache[cache_key]
                print(cached_result.to_json(), file=sys.stdout, flush=True)
                return cached_result
        
        try:
            # Step 1: Fetch raw data with retry logic
            raw_data = self._fetch_with_retry()
            
            # Step 2: Parse into standardized format
            parsed_data = self.parse(raw_data)
            
            # Step 3: Validate output format
            if not isinstance(parsed_data, list):
                raise ParseError(
                    f"parse() must return a list, got {type(parsed_data).__name__}"
                )
            
            # Convert dataclasses to dicts if needed
            serializable_data = []
            for item in parsed_data:
                if is_dataclass(item):
                    serializable_data.append(asdict(item))
                elif isinstance(item, dict):
                    serializable_data.append(item)
                else:
                    raise ParseError(
                        f"parse() must return list of dicts or dataclasses, "
                        f"got {type(item).__name__}"
                    )
            
            # Step 4: Create success result
            result = CollectorResult(
                status="success",
                collector=self.name,
                timestamp=timestamp,
                count=len(serializable_data),
                data=serializable_data,
                metadata=self.metadata if self.metadata else None
            )
            
            # Cache result if idempotency is enabled
            if self.enable_idempotency:
                self._idempotency_cache[cache_key] = result
            
        except CollectorError as e:
            # Collector-specific errors (FetchError, ParseError)
            result = CollectorResult(
                status="error",
                collector=self.name,
                timestamp=timestamp,
                error=str(e),
                error_type=e.__class__.__name__,
                traceback=traceback.format_exc()
            )
            
        except Exception as e:
            # Unexpected errors
            result = CollectorResult(
                status="error",
                collector=self.name,
                timestamp=timestamp,
                error=f"Unexpected error: {str(e)}",
                error_type=e.__class__.__name__,
                traceback=traceback.format_exc()
            )
        
        # Output JSON to stdout (captured by script runner)
        print(result.to_json(), file=sys.stdout, flush=True)
        
        return result
    
    def _fetch_with_retry(self) -> Any:
        """
        Execute fetch() with retry logic and exponential backoff.
        
        Returns:
            Raw data from fetch()
            
        Raises:
            FetchError: If all retry attempts fail
        """
        last_exception: Optional[Exception] = None
        
        for attempt in range(self.max_retries + 1):
            try:
                return self.fetch()
            except (FetchError, ConnectionError, TimeoutError, Exception) as e:
                last_exception = e
                
                if attempt == self.max_retries:
                    raise FetchError(
                        f"Failed to fetch data after {self.max_retries} retries: {e}"
                    ) from e
                
                sleep_time = self.backoff_factor * (2 ** attempt)
                logger.warning(
                    "Fetch attempt failed, retrying",
                    extra={
                        "attempt": attempt + 1,
                        "max_attempts": self.max_retries + 1,
                        "error": str(e),
                        "retry_in_seconds": round(sleep_time, 2),
                    },
                )
                
                import time
                time.sleep(sleep_time)
        
        # Should never reach here, but for type safety
        if last_exception:
            raise last_exception
        raise FetchError("Retry logic failed unexpectedly")
    
    def validate_data(self, data: list[dict], required_fields: list[str]) -> None:
        """
        Helper method to validate that parsed data contains required fields.
        
        Useful for ensuring data quality before returning from parse().
        
        Args:
            data: List of dicts to validate
            required_fields: List of field names that must be present in each item
            
        Raises:
            ParseError: If any item is missing required fields
            
        Example:
            ```python
            def parse(self, raw_data):
                items = [{"id": x["id"], "name": x["name"]} for x in raw_data]
                self.validate_data(items, required_fields=["id", "name"])
                return items
            ```
        """
        for i, item in enumerate(data):
            if not isinstance(item, dict):
                raise ParseError(f"Item {i} is not a dict: {type(item).__name__}")
            
            missing_fields = [f for f in required_fields if f not in item]
            if missing_fields:
                raise ParseError(
                    f"Item {i} missing required fields: {', '.join(missing_fields)}"
                )


# Example implementation for reference
class ExampleCollector(BaseCollector):
    """
    Example collector showing the minimal implementation required.
    
    This is a reference implementation - not meant to be used in production.
    """
    
    def fetch(self) -> dict:
        """Fetch example data."""
        # In a real collector, this would make HTTP requests, API calls, etc.
        return {
            "items": [
                {"id": 1, "title": "Item One", "value": 100},
                {"id": 2, "title": "Item Two", "value": 200},
            ]
        }
    
    def parse(self, raw_data: dict) -> list[dict]:
        """Parse example data."""
        # Transform raw data into standardized format
        items = [
            {
                "id": item["id"],
                "title": item["title"],
                "value": item["value"],
            }
            for item in raw_data["items"]
        ]
        
        # Validate the data
        self.validate_data(items, required_fields=["id", "title"])
        
        return items


if __name__ == "__main__":
    # Demo: run the example collector
    collector = ExampleCollector(
        metadata={"version": "1.0", "source": "example"}
    )
    result = collector.run()
    
    # Exit with appropriate code
    sys.exit(0 if result.status == "success" else 1)

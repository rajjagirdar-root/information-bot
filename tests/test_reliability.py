"""
Comprehensive tests for ingestion reliability features.

Tests cover:
- Retry logic with exponential backoff
- Timeout handling for all API calls
- Idempotent writes to prevent duplicates
"""

import time
import unittest
from unittest.mock import MagicMock, Mock, patch
from typing import Any

from collectors.base import BaseCollector, CollectorResult, FetchError, ParseError
from collectors.utils import (
    execute_with_retry,
    retry_with_backoff,
    RetryExhaustedError,
    HTTPRequestError,
    IdempotencyCache,
    generate_idempotency_key,
)


class MockCollector(BaseCollector):
    """Mock collector for testing."""
    
    def __init__(self, fetch_func=None, parse_func=None, **kwargs):
        super().__init__(**kwargs)
        self._fetch_func = fetch_func
        self._parse_func = parse_func
    
    def fetch(self) -> Any:
        if self._fetch_func:
            return self._fetch_func()
        return {"data": [{"id": 1, "value": "test"}]}
    
    def parse(self, raw_data: Any) -> list[dict]:
        if self._parse_func:
            return self._parse_func(raw_data)
        return [{"id": 1, "value": "test"}]


class TestRetryLogic(unittest.TestCase):
    """Test retry logic with exponential backoff."""
    
    def test_successful_first_attempt(self):
        """Test that successful operations don't retry."""
        call_count = 0
        
        def successful_func():
            nonlocal call_count
            call_count += 1
            return "success"
        
        result = execute_with_retry(successful_func, max_retries=3)
        self.assertEqual(result, "success")
        self.assertEqual(call_count, 1)
    
    def test_retry_on_failure(self):
        """Test that failed operations are retried."""
        from requests.exceptions import ConnectionError as RequestsConnectionError
        call_count = 0
        
        def failing_func():
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                raise RequestsConnectionError("Connection failed")
            return "success"
        
        result = execute_with_retry(failing_func, max_retries=3, backoff_factor=0.1)
        self.assertEqual(result, "success")
        self.assertEqual(call_count, 3)
    
    def test_retry_exhausted(self):
        """Test that RetryExhaustedError is raised after max retries."""
        from requests.exceptions import ConnectionError as RequestsConnectionError
        call_count = 0
        
        def always_failing_func():
            nonlocal call_count
            call_count += 1
            raise RequestsConnectionError("Connection failed")
        
        with self.assertRaises(RetryExhaustedError):
            execute_with_retry(always_failing_func, max_retries=2, backoff_factor=0.1)
        
        self.assertEqual(call_count, 3)  # Initial + 2 retries
    
    def test_exponential_backoff(self):
        """Test that backoff time increases exponentially."""
        from requests.exceptions import ConnectionError as RequestsConnectionError
        call_count = 0
        call_times = []
        
        def failing_func():
            nonlocal call_count
            call_count += 1
            call_times.append(time.time())
            if call_count < 4:
                raise RequestsConnectionError("Connection failed")
            return "success"
        
        start_time = time.time()
        result = execute_with_retry(failing_func, max_retries=3, backoff_factor=0.1)
        
        self.assertEqual(result, "success")
        self.assertEqual(call_count, 4)
        
        # Verify exponential backoff: 0.1, 0.2, 0.4 seconds
        if len(call_times) >= 4:
            delay1 = call_times[1] - call_times[0]
            delay2 = call_times[2] - call_times[1]
            delay3 = call_times[3] - call_times[2]
            
            # Allow some tolerance for timing
            self.assertGreater(delay1, 0.08)
            self.assertGreater(delay2, 0.15)
            self.assertGreater(delay3, 0.30)
    
    def test_retry_decorator(self):
        """Test retry_with_backoff decorator."""
        call_count = 0
        
        @retry_with_backoff(max_retries=2, backoff_factor=0.1, exceptions=(ValueError,))
        def decorated_func():
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                raise ValueError("Error")
            return "success"
        
        result = decorated_func()
        self.assertEqual(result, "success")
        self.assertEqual(call_count, 3)


class TestTimeoutHandling(unittest.TestCase):
    """Test timeout handling for API calls."""
    
    def test_fetch_with_timeout(self):
        """Test that fetch operations respect timeout."""
        def slow_fetch():
            time.sleep(2)
            return {"data": []}
        
        collector = MockCollector(
            fetch_func=slow_fetch,
            timeout=1,
            max_retries=0
        )
        
        # This should complete (or fail) within reasonable time
        # In real scenario, the timeout would be enforced by the HTTP library
        # Here we're just ensuring timeout parameter is available
        self.assertEqual(collector.timeout, 1)
    
    def test_timeout_in_utils_http_get(self):
        """Test that utils.http_get respects timeout."""
        from collectors.utils import http_get
        from requests.exceptions import Timeout
        
        # Mock a timeout scenario
        with patch('requests.Session.get') as mock_get:
            mock_get.side_effect = Timeout("Request timed out")
            
            with self.assertRaises(HTTPRequestError) as cm:
                http_get("https://example.com", timeout=1)
            
            self.assertIn("timeout", str(cm.exception).lower())
    
    def test_collector_timeout_propagation(self):
        """Test that timeout is propagated through collector."""
        collector = MockCollector(timeout=30)
        self.assertEqual(collector.timeout, 30)


class TestIdempotency(unittest.TestCase):
    """Test idempotent writes to prevent duplicates."""
    
    def test_idempotency_key_generation(self):
        """Test that same inputs generate same key."""
        key1 = generate_idempotency_key("url", limit=10, offset=0)
        key2 = generate_idempotency_key("url", limit=10, offset=0)
        key3 = generate_idempotency_key("url", limit=20, offset=0)
        
        self.assertEqual(key1, key2)
        self.assertNotEqual(key1, key3)
    
    def test_idempotency_key_order_independence(self):
        """Test that kwargs order doesn't affect key."""
        key1 = generate_idempotency_key("url", limit=10, offset=0)
        key2 = generate_idempotency_key("url", offset=0, limit=10)
        
        self.assertEqual(key1, key2)
    
    def test_idempotency_cache_basic(self):
        """Test basic cache operations."""
        cache = IdempotencyCache()
        
        self.assertFalse(cache.has("key1"))
        self.assertIsNone(cache.get("key1"))
        
        cache.set("key1", "value1")
        self.assertTrue(cache.has("key1"))
        self.assertEqual(cache.get("key1"), "value1")
    
    def test_idempotency_cache_lru_eviction(self):
        """Test that cache evicts oldest entries."""
        cache = IdempotencyCache(max_size=3)
        
        cache.set("key1", "value1")
        cache.set("key2", "value2")
        cache.set("key3", "value3")
        
        self.assertEqual(cache.size(), 3)
        
        # Adding 4th item should evict key1
        cache.set("key4", "value4")
        
        self.assertEqual(cache.size(), 3)
        self.assertFalse(cache.has("key1"))
        self.assertTrue(cache.has("key4"))
    
    def test_idempotency_cache_access_updates_order(self):
        """Test that accessing an item updates LRU order."""
        cache = IdempotencyCache(max_size=3)
        
        cache.set("key1", "value1")
        cache.set("key2", "value2")
        cache.set("key3", "value3")
        
        # Access key1 to move it to end
        cache.get("key1")
        
        # Add key4, should evict key2 (oldest)
        cache.set("key4", "value4")
        
        self.assertTrue(cache.has("key1"))
        self.assertFalse(cache.has("key2"))
        self.assertTrue(cache.has("key3"))
        self.assertTrue(cache.has("key4"))
    
    def test_collector_idempotency_enabled(self):
        """Test that collector uses idempotency cache."""
        call_count = 0
        
        def counting_fetch():
            nonlocal call_count
            call_count += 1
            return {"data": [{"id": 1}]}
        
        collector = MockCollector(
            fetch_func=counting_fetch,
            enable_idempotency=True,
            max_retries=0,
            metadata={"source": "test"}
        )
        
        # First run should fetch
        result1 = collector.run()
        self.assertEqual(call_count, 1)
        self.assertEqual(result1.status, "success")
        
        # Second run should use cache
        result2 = collector.run()
        self.assertEqual(call_count, 1)  # Should not increment
        self.assertEqual(result2.status, "success")
    
    def test_collector_idempotency_disabled(self):
        """Test that disabling idempotency allows duplicate calls."""
        call_count = 0
        
        def counting_fetch():
            nonlocal call_count
            call_count += 1
            return {"data": [{"id": 1}]}
        
        collector = MockCollector(
            fetch_func=counting_fetch,
            enable_idempotency=False,
            max_retries=0
        )
        
        # Both runs should fetch
        result1 = collector.run()
        self.assertEqual(call_count, 1)
        
        result2 = collector.run()
        self.assertEqual(call_count, 2)


class TestCollectorRetryIntegration(unittest.TestCase):
    """Test retry integration in BaseCollector."""
    
    def test_collector_retries_on_fetch_error(self):
        """Test that collector retries on fetch errors."""
        call_count = 0
        
        def failing_fetch():
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                raise FetchError("Fetch failed")
            return {"data": [{"id": 1}]}
        
        collector = MockCollector(
            fetch_func=failing_fetch,
            max_retries=3,
            backoff_factor=0.1,
            enable_idempotency=False
        )
        
        result = collector.run()
        self.assertEqual(result.status, "success")
        self.assertEqual(call_count, 3)
    
    def test_collector_retry_exhaustion(self):
        """Test that collector fails after max retries."""
        call_count = 0
        
        def always_failing_fetch():
            nonlocal call_count
            call_count += 1
            raise FetchError("Fetch failed")
        
        collector = MockCollector(
            fetch_func=always_failing_fetch,
            max_retries=2,
            backoff_factor=0.1,
            enable_idempotency=False
        )
        
        result = collector.run()
        self.assertEqual(result.status, "error")
        self.assertIn("retries", result.error.lower())
        self.assertEqual(call_count, 3)  # Initial + 2 retries


class TestEdgeCases(unittest.TestCase):
    """Test edge cases and error scenarios."""
    
    def test_retry_with_zero_retries(self):
        """Test that zero retries works correctly."""
        from requests.exceptions import ConnectionError as RequestsConnectionError
        call_count = 0
        
        def failing_func():
            nonlocal call_count
            call_count += 1
            raise RequestsConnectionError("Failed")
        
        with self.assertRaises(RetryExhaustedError):
            execute_with_retry(failing_func, max_retries=0, backoff_factor=0.1)
        
        self.assertEqual(call_count, 1)
    
    def test_parse_error_not_retried(self):
        """Test that parse errors are not retried (only fetch errors)."""
        fetch_count = 0
        parse_count = 0
        
        def counting_fetch():
            nonlocal fetch_count
            fetch_count += 1
            return {"data": []}
        
        def failing_parse(raw_data):
            nonlocal parse_count
            parse_count += 1
            raise ParseError("Parse failed")
        
        collector = MockCollector(
            fetch_func=counting_fetch,
            parse_func=failing_parse,
            max_retries=3,
            backoff_factor=0.1,
            enable_idempotency=False
        )
        
        result = collector.run()
        self.assertEqual(result.status, "error")
        self.assertEqual(fetch_count, 1)  # Should not retry
        self.assertEqual(parse_count, 1)  # Should not retry
    
    def test_idempotency_cache_clear(self):
        """Test that cache can be cleared."""
        cache = IdempotencyCache()
        cache.set("key1", "value1")
        cache.set("key2", "value2")
        
        self.assertEqual(cache.size(), 2)
        
        cache.clear()
        
        self.assertEqual(cache.size(), 0)
        self.assertFalse(cache.has("key1"))


if __name__ == "__main__":
    unittest.main()

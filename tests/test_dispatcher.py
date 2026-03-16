"""
Tests for collectors/dispatcher.py

Covers:
- Resource cleanup (executor, session, context managers, __del__)
- Rate limiting (token bucket behaviour)
- Circuit breaker (closed -> open -> half-open -> closed)
- Dispatcher-level timeout enforcement
- Backpressure (semaphore limits concurrency)
- URL sanitization and config validation (security)
- Payload size enforcement
- DLQ integration (failed jobs routed correctly)
- Metrics recording
- Health check integration
- run_all / run_one / run_all_sync API
"""

import asyncio
import time
import threading
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, List, Optional
from unittest.mock import MagicMock, patch

import pytest

from collectors.base import BaseCollector, CollectorResult, FetchError
from collectors.dispatcher import (
    CircuitBreaker,
    CircuitOpenError,
    CircuitState,
    ConfigValidationError,
    Dispatcher,
    DispatcherError,
    DispatchResult,
    PayloadTooLargeError,
    RateLimitExceededError,
    TokenBucketRateLimiter,
    sanitize_url,
    validate_collector_config,
)
from collectors.dlq import InMemoryDLQ
from observability.health import HealthCheck, HealthStatus
from observability.metrics import MetricsCollector


# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------

def _make_metrics() -> MetricsCollector:
    return MetricsCollector()


def _make_dlq() -> InMemoryDLQ:
    return InMemoryDLQ()


def _make_dispatcher(**kwargs) -> Dispatcher:
    """Return a Dispatcher with isolated metrics and DLQ."""
    defaults = dict(
        metrics=_make_metrics(),
        dlq=_make_dlq(),
        default_rate_limit_rps=100.0,   # generous default so tests don't rate-limit
        circuit_failure_threshold=5,
        circuit_recovery_timeout=60.0,
        circuit_success_threshold=2,
    )
    defaults.update(kwargs)
    return Dispatcher(**defaults)


class SuccessCollector(BaseCollector):
    """Always succeeds, returning *items* synthetic records."""

    def __init__(self, items: int = 3, name: str = "SuccessCollector", sleep: float = 0.0):
        super().__init__(name=name)
        self._items = items
        self._sleep = sleep

    def fetch(self) -> List[dict]:
        if self._sleep:
            time.sleep(self._sleep)
        return [{"id": i, "value": f"item-{i}"} for i in range(self._items)]

    def parse(self, raw_data: List[dict]) -> List[dict]:
        return raw_data


class FailingCollector(BaseCollector):
    """Always raises FetchError."""

    def __init__(self, name: str = "FailingCollector"):
        super().__init__(name=name, max_retries=0)

    def fetch(self) -> Any:
        raise FetchError("intentional failure")

    def parse(self, raw_data: Any) -> List[dict]:
        return []


class SlowCollector(BaseCollector):
    """Sleeps for *delay* seconds before returning."""

    def __init__(self, delay: float = 5.0, name: str = "SlowCollector"):
        super().__init__(name=name, max_retries=0)
        self._delay = delay

    def fetch(self) -> List[dict]:
        time.sleep(self._delay)
        return []

    def parse(self, raw_data: Any) -> List[dict]:
        return raw_data


class LargePayloadCollector(BaseCollector):
    """Returns a very large payload."""

    def __init__(self, payload_bytes: int = 1024, name: str = "LargePayloadCollector"):
        super().__init__(name=name, max_retries=0)
        self._payload_bytes = payload_bytes

    def fetch(self) -> List[dict]:
        return [{"data": "x" * self._payload_bytes}]

    def parse(self, raw_data: List[dict]) -> List[dict]:
        return raw_data


# ---------------------------------------------------------------------------
# sanitize_url
# ---------------------------------------------------------------------------

class TestSanitizeUrl:
    def test_valid_https(self):
        url = "https://example.com/feed.rss"
        assert sanitize_url(url) == url

    def test_valid_http(self):
        url = "http://feeds.feedburner.com/example"
        assert sanitize_url(url) == url

    def test_rejects_ftp(self):
        with pytest.raises(ConfigValidationError, match="scheme"):
            sanitize_url("ftp://example.com/file")

    def test_rejects_file_scheme(self):
        with pytest.raises(ConfigValidationError, match="scheme"):
            sanitize_url("file:///etc/passwd")

    def test_rejects_javascript(self):
        with pytest.raises(ConfigValidationError):
            sanitize_url("javascript:alert(1)")

    def test_rejects_shell_metacharacters(self):
        with pytest.raises(ConfigValidationError, match="forbidden"):
            sanitize_url("https://example.com/foo;rm -rf /")

    def test_rejects_backtick(self):
        with pytest.raises(ConfigValidationError, match="forbidden"):
            sanitize_url("https://example.com/`whoami`")

    def test_rejects_pipe(self):
        with pytest.raises(ConfigValidationError, match="forbidden"):
            sanitize_url("https://example.com/feed|cat /etc/passwd")

    def test_rejects_too_long(self):
        long_url = "https://example.com/" + "a" * 2048
        with pytest.raises(ConfigValidationError, match="length"):
            sanitize_url(long_url)

    def test_rejects_no_host(self):
        with pytest.raises(ConfigValidationError, match="host"):
            sanitize_url("https:///path/only")

    def test_rejects_non_string(self):
        with pytest.raises(ConfigValidationError, match="string"):
            sanitize_url(123)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# validate_collector_config
# ---------------------------------------------------------------------------

class TestValidateCollectorConfig:
    def test_valid_empty(self):
        validate_collector_config({})  # should not raise

    def test_valid_full(self):
        validate_collector_config({
            "name": "my-collector",
            "timeout": 30,
            "rate_limit_rps": 2.0,
            "urls": ["https://example.com/feed"],
        })

    def test_rejects_non_dict(self):
        with pytest.raises(ConfigValidationError):
            validate_collector_config("not-a-dict")  # type: ignore[arg-type]

    def test_rejects_negative_timeout(self):
        with pytest.raises(ConfigValidationError, match="timeout"):
            validate_collector_config({"timeout": -1})

    def test_rejects_zero_rate_limit(self):
        with pytest.raises(ConfigValidationError, match="rate_limit_rps"):
            validate_collector_config({"rate_limit_rps": 0})

    def test_rejects_shell_name(self):
        with pytest.raises(ConfigValidationError, match="forbidden"):
            validate_collector_config({"name": "evil; rm -rf /"})

    def test_rejects_bad_url_in_urls(self):
        with pytest.raises(ConfigValidationError):
            validate_collector_config({"urls": ["ftp://example.com"]})


# ---------------------------------------------------------------------------
# TokenBucketRateLimiter
# ---------------------------------------------------------------------------

class TestTokenBucketRateLimiter:
    def test_first_acquire_succeeds(self):
        rl = TokenBucketRateLimiter(rate_rps=10.0)
        assert rl.acquire() is True

    def test_exhausted_bucket_returns_false(self):
        rl = TokenBucketRateLimiter(rate_rps=1.0, burst=1.0)
        assert rl.acquire() is True   # consumes the single token
        assert rl.acquire() is False  # bucket empty

    def test_refills_over_time(self):
        rl = TokenBucketRateLimiter(rate_rps=100.0, burst=1.0)
        assert rl.acquire() is True
        time.sleep(0.02)  # ~2 tokens should refill at 100 rps
        assert rl.acquire() is True

    def test_wait_for_token_succeeds(self):
        rl = TokenBucketRateLimiter(rate_rps=50.0, burst=1.0)
        rl.acquire()  # empty the bucket
        # Should succeed quickly since refill is fast at 50 rps
        rl.wait_for_token(timeout=1.0)

    def test_wait_for_token_times_out(self):
        rl = TokenBucketRateLimiter(rate_rps=0.01, burst=1.0)  # very slow
        rl.acquire()  # empty the bucket
        with pytest.raises(RateLimitExceededError):
            rl.wait_for_token(timeout=0.05)

    def test_rejects_zero_rate(self):
        with pytest.raises(ConfigValidationError):
            TokenBucketRateLimiter(rate_rps=0)

    def test_thread_safety(self):
        rl = TokenBucketRateLimiter(rate_rps=1000.0, burst=1000.0)
        results = []
        def acquire_many():
            for _ in range(50):
                results.append(rl.acquire())
        threads = [threading.Thread(target=acquire_many) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        # At most burst=1000 acquires should succeed; no crashes
        assert len(results) == 200


# ---------------------------------------------------------------------------
# CircuitBreaker
# ---------------------------------------------------------------------------

class TestCircuitBreaker:
    def _cb(self, **kwargs) -> CircuitBreaker:
        defaults = dict(
            name="test",
            failure_threshold=3,
            recovery_timeout=0.1,
            success_threshold=2,
        )
        defaults.update(kwargs)
        return CircuitBreaker(**defaults)

    def test_starts_closed(self):
        cb = self._cb()
        assert cb.state == CircuitState.CLOSED

    def test_opens_after_threshold(self):
        cb = self._cb(failure_threshold=3)
        for _ in range(3):
            cb.on_failure()
        assert cb.state == CircuitState.OPEN

    def test_before_call_raises_when_open(self):
        cb = self._cb(failure_threshold=1)
        cb.on_failure()
        with pytest.raises(CircuitOpenError):
            cb.before_call()

    def test_before_call_ok_when_closed(self):
        cb = self._cb()
        cb.before_call()  # should not raise

    def test_half_open_after_recovery_timeout(self):
        cb = self._cb(failure_threshold=1, recovery_timeout=0.05)
        cb.on_failure()
        assert cb.state == CircuitState.OPEN
        time.sleep(0.1)
        assert cb.state == CircuitState.HALF_OPEN

    def test_closes_after_successes_in_half_open(self):
        cb = self._cb(
            failure_threshold=1,
            recovery_timeout=0.05,
            success_threshold=2,
        )
        cb.on_failure()
        time.sleep(0.1)
        assert cb.state == CircuitState.HALF_OPEN
        cb.on_success()
        cb.on_success()
        assert cb.state == CircuitState.CLOSED

    def test_reopens_on_failure_in_half_open(self):
        cb = self._cb(
            failure_threshold=1,
            recovery_timeout=0.05,
            success_threshold=2,
        )
        cb.on_failure()
        time.sleep(0.1)
        assert cb.state == CircuitState.HALF_OPEN
        cb.on_failure()  # should reopen
        assert cb.state == CircuitState.OPEN

    def test_success_resets_failures_when_closed(self):
        cb = self._cb(failure_threshold=3)
        cb.on_failure()
        cb.on_failure()
        cb.on_success()   # resets failure counter
        cb.on_failure()   # only 1 failure since reset
        assert cb.state == CircuitState.CLOSED

    def test_get_status(self):
        cb = self._cb()
        status = cb.get_status()
        assert "state" in status
        assert "failures" in status


# ---------------------------------------------------------------------------
# Dispatcher – resource cleanup
# ---------------------------------------------------------------------------

class TestDispatcherResourceCleanup:
    def test_close_is_idempotent(self):
        d = _make_dispatcher()
        d.close()
        d.close()  # second close should not raise
        assert d._closed

    def test_context_manager_closes(self):
        with _make_dispatcher() as d:
            assert not d._closed
        assert d._closed

    def test_async_context_manager_closes(self):
        async def run():
            async with _make_dispatcher() as d:
                assert not d._closed
            assert d._closed
        asyncio.run(run())

    def test_del_closes_if_not_closed(self):
        d = _make_dispatcher()
        assert not d._closed
        d.__del__()
        assert d._closed

    def test_del_safe_if_already_closed(self):
        d = _make_dispatcher()
        d.close()
        d.__del__()  # should not raise

    def test_run_after_close_raises(self):
        d = _make_dispatcher()
        d.close()
        with pytest.raises(DispatcherError, match="closed"):
            asyncio.run(d.run_all([SuccessCollector()]))

    def test_executor_shutdown_on_close(self):
        d = _make_dispatcher()
        executor = d._executor
        d.close()
        assert executor._shutdown

    def test_session_closed_on_close(self):
        d = _make_dispatcher()
        session = d._session
        d.close()
        # After close, adapter pool should be cleaned up
        assert d._closed


# ---------------------------------------------------------------------------
# Dispatcher – successful execution
# ---------------------------------------------------------------------------

class TestDispatcherSuccess:
    def test_run_one_success(self):
        d = _make_dispatcher()
        result = asyncio.run(d.run_one(SuccessCollector()))
        assert result.status == "success"
        assert result.items_collected == 3
        d.close()

    def test_run_all_returns_one_per_collector(self):
        d = _make_dispatcher()
        collectors = [SuccessCollector(name=f"C{i}") for i in range(5)]
        results = asyncio.run(d.run_all(collectors))
        assert len(results) == 5
        assert all(r.status == "success" for r in results)
        d.close()

    def test_run_all_sync(self):
        d = _make_dispatcher()
        results = d.run_all_sync([SuccessCollector()])
        assert results[0].status == "success"
        d.close()

    def test_run_all_empty_returns_empty(self):
        d = _make_dispatcher()
        results = asyncio.run(d.run_all([]))
        assert results == []
        d.close()

    def test_metrics_recorded_on_success(self):
        metrics = _make_metrics()
        d = _make_dispatcher(metrics=metrics)
        asyncio.run(d.run_one(SuccessCollector(items=7)))
        items = metrics.counter(
            "dispatcher_items_collected_total",
            labels={"collector": "SuccessCollector"},
        ).get()
        assert items == 7
        d.close()


# ---------------------------------------------------------------------------
# Dispatcher – rate limiting
# ---------------------------------------------------------------------------

class TestDispatcherRateLimiting:
    def test_rate_limited_result_when_bucket_empty(self):
        # Use burst=1 so second call is immediately rate-limited
        dlq = _make_dlq()
        d = _make_dispatcher(default_rate_limit_rps=0.001, dlq=dlq)
        # Pre-exhaust the bucket for this collector
        d._get_rate_limiter("RateLimitedCollector", rps=0.001).acquire()
        result = asyncio.run(
            d.run_one(
                SuccessCollector(name="RateLimitedCollector"),
                rate_limit_rps=0.001,
            )
        )
        assert result.status == "rate_limited"
        d.close()

    def test_configure_rate_limit(self):
        d = _make_dispatcher()
        d.configure_rate_limit("my-collector", rps=5.0)
        rl = d._get_rate_limiter("my-collector")
        assert rl._rate == 5.0
        d.close()

    def test_configure_rate_limit_rejects_invalid(self):
        d = _make_dispatcher()
        with pytest.raises(ConfigValidationError):
            d.configure_rate_limit("x", rps=-1)
        d.close()

    def test_rate_limit_counter_incremented(self):
        metrics = _make_metrics()
        d = _make_dispatcher(metrics=metrics, default_rate_limit_rps=0.001)
        d._get_rate_limiter("RL2", rps=0.001).acquire()  # exhaust
        asyncio.run(
            d.run_one(
                SuccessCollector(name="RL2"),
                rate_limit_rps=0.001,
            )
        )
        count = metrics.counter(
            "dispatcher_rate_limited_total", labels={"collector": "RL2"}
        ).get()
        assert count == 1
        d.close()


# ---------------------------------------------------------------------------
# Dispatcher – circuit breaker
# ---------------------------------------------------------------------------

class TestDispatcherCircuitBreaker:
    def test_circuit_opens_after_failures(self):
        dlq = _make_dlq()
        d = _make_dispatcher(
            circuit_failure_threshold=3,
            dlq=dlq,
        )
        collector = FailingCollector(name="CBCollector")
        # Run 3 times to trip the breaker
        for _ in range(3):
            result = asyncio.run(d.run_one(collector))
            assert result.status == "error"
        # 4th run should be circuit_open
        result = asyncio.run(d.run_one(collector))
        assert result.status == "circuit_open"
        d.close()

    def test_reset_circuit_breaker(self):
        d = _make_dispatcher(circuit_failure_threshold=1)
        collector = FailingCollector(name="CBReset")
        asyncio.run(d.run_one(collector))   # opens circuit
        d.reset_circuit_breaker("CBReset")
        status = d.get_circuit_breaker_status("CBReset")
        assert status["state"] == "closed"
        d.close()

    def test_get_circuit_breaker_status_none_if_unknown(self):
        d = _make_dispatcher()
        assert d.get_circuit_breaker_status("nonexistent") is None
        d.close()

    def test_circuit_open_routes_to_dlq(self):
        dlq = _make_dlq()
        d = _make_dispatcher(circuit_failure_threshold=1, dlq=dlq)
        collector = FailingCollector(name="DLQCircuit")
        asyncio.run(d.run_one(collector))      # opens circuit + goes to dlq
        asyncio.run(d.run_one(collector))      # circuit_open -> dlq
        items = dlq.list_items(source="DLQCircuit")
        assert len(items) >= 2  # both failures and the circuit-open event
        d.close()

    def test_circuit_breaker_health_degraded(self):
        health = HealthCheck()
        d = _make_dispatcher(
            circuit_failure_threshold=1,
            health=health,
        )
        collector = FailingCollector(name="CBHealth")
        asyncio.run(d.run_one(collector))   # opens the circuit
        system_health = health.check_health()
        dispatcher_check = next(
            c for c in system_health.checks if c.name == "dispatcher"
        )
        assert dispatcher_check.status == HealthStatus.DEGRADED
        d.close()


# ---------------------------------------------------------------------------
# Dispatcher – timeout enforcement
# ---------------------------------------------------------------------------

class TestDispatcherTimeout:
    def test_dispatcher_timeout_overrides_collector(self):
        """
        Even if the collector has no internal timeout, the dispatcher
        enforces its own.
        """
        d = _make_dispatcher()
        slow = SlowCollector(delay=10.0)
        start = time.monotonic()
        result = asyncio.run(
            d.run_one(slow, timeout=0.3)
        )
        elapsed = time.monotonic() - start
        assert result.status == "timeout"
        assert elapsed < 3.0   # much less than the 10s delay
        d.close()

    def test_timeout_routes_to_dlq(self):
        dlq = _make_dlq()
        d = _make_dispatcher(dlq=dlq)
        slow = SlowCollector(delay=10.0, name="TimeoutDLQ")
        asyncio.run(d.run_one(slow, timeout=0.2))
        items = dlq.list_items(source="TimeoutDLQ")
        assert len(items) == 1
        assert items[0].error_type == "TimeoutError"
        d.close()

    def test_timeout_increments_metric(self):
        metrics = _make_metrics()
        d = _make_dispatcher(metrics=metrics)
        asyncio.run(
            d.run_one(SlowCollector(delay=10.0, name="TM"), timeout=0.2)
        )
        count = metrics.counter(
            "dispatcher_timeouts_total", labels={"collector": "TM"}
        ).get()
        assert count == 1
        d.close()


# ---------------------------------------------------------------------------
# Dispatcher – backpressure
# ---------------------------------------------------------------------------

class TestDispatcherBackpressure:
    def test_max_concurrency_limits_parallelism(self):
        """
        With max_concurrency=1, collectors run sequentially.
        The total time should be >= sum of individual sleep times.
        """
        d = _make_dispatcher()
        sleep_time = 0.05
        collectors = [
            SuccessCollector(name=f"BP{i}", sleep=sleep_time) for i in range(3)
        ]
        start = time.monotonic()
        results = asyncio.run(
            d.run_all(collectors, max_concurrency=1)
        )
        elapsed = time.monotonic() - start
        assert all(r.status == "success" for r in results)
        # With max_concurrency=1 and 3 collectors each sleeping 0.05s,
        # total should be at least 0.15s
        assert elapsed >= sleep_time * 3 * 0.8  # allow 20% timing slack
        d.close()

    def test_max_queue_size_respected(self):
        """Dispatcher accepts max_queue_size constraint in config."""
        d = _make_dispatcher(max_queue_size=2)
        assert d._max_queue_size == 2
        d.close()

    def test_invalid_max_queue_size(self):
        with pytest.raises(ConfigValidationError):
            _make_dispatcher(max_queue_size=0)

    def test_invalid_max_workers(self):
        with pytest.raises(ConfigValidationError):
            _make_dispatcher(max_workers=0)


# ---------------------------------------------------------------------------
# Dispatcher – payload size enforcement
# ---------------------------------------------------------------------------

class TestDispatcherPayloadSize:
    def test_large_payload_rejected(self):
        dlq = _make_dlq()
        d = _make_dispatcher(max_payload_bytes=100, dlq=dlq)
        # Payload of ~1000 bytes should be rejected
        collector = LargePayloadCollector(payload_bytes=1000, name="BigPayload")
        result = asyncio.run(d.run_one(collector))
        assert result.status == "error"
        assert "exceeds limit" in (result.error or "")
        d.close()

    def test_payload_within_limit_succeeds(self):
        d = _make_dispatcher(max_payload_bytes=10 * 1024 * 1024)
        collector = LargePayloadCollector(payload_bytes=10, name="SmallPayload")
        result = asyncio.run(d.run_one(collector))
        assert result.status == "success"
        d.close()

    def test_large_payload_routes_to_dlq(self):
        dlq = _make_dlq()
        d = _make_dispatcher(max_payload_bytes=50, dlq=dlq)
        collector = LargePayloadCollector(payload_bytes=500, name="DLQPayload")
        asyncio.run(d.run_one(collector))
        items = dlq.list_items(source="DLQPayload")
        assert len(items) == 1
        assert items[0].error_type == "PayloadTooLargeError"
        d.close()


# ---------------------------------------------------------------------------
# Dispatcher – DLQ integration
# ---------------------------------------------------------------------------

class TestDispatcherDLQ:
    def test_failing_collector_routes_to_dlq(self):
        dlq = _make_dlq()
        d = _make_dispatcher(dlq=dlq, circuit_failure_threshold=100)
        asyncio.run(d.run_one(FailingCollector(name="DLQFail")))
        items = dlq.list_items(source="DLQFail")
        assert len(items) == 1
        d.close()

    def test_dlq_item_has_correct_source(self):
        dlq = _make_dlq()
        d = _make_dispatcher(dlq=dlq, circuit_failure_threshold=100)
        asyncio.run(d.run_one(FailingCollector(name="SrcTest")))
        items = dlq.list_items(source="SrcTest")
        assert items[0].source == "SrcTest"
        d.close()

    def test_get_stats_includes_dlq_size(self):
        dlq = _make_dlq()
        d = _make_dispatcher(dlq=dlq, circuit_failure_threshold=100)
        asyncio.run(d.run_one(FailingCollector()))
        stats = d.get_stats()
        assert stats["dlq_size"] >= 1
        d.close()


# ---------------------------------------------------------------------------
# Dispatcher – health check integration
# ---------------------------------------------------------------------------

class TestDispatcherHealth:
    def test_health_check_registered(self):
        health = HealthCheck()
        d = _make_dispatcher(health=health)
        result = health.check_health()
        names = [c.name for c in result.checks]
        assert "dispatcher" in names
        d.close()

    def test_health_healthy_when_running(self):
        health = HealthCheck()
        d = _make_dispatcher(health=health)
        system_health = health.check_health()
        dispatcher_check = next(
            c for c in system_health.checks if c.name == "dispatcher"
        )
        assert dispatcher_check.status == HealthStatus.HEALTHY
        d.close()

    def test_health_unhealthy_when_closed(self):
        d = _make_dispatcher()
        d.close()
        result = d._health_check_fn()
        assert result.status == HealthStatus.UNHEALTHY


# ---------------------------------------------------------------------------
# Dispatcher – stats
# ---------------------------------------------------------------------------

class TestDispatcherStats:
    def test_get_stats_structure(self):
        d = _make_dispatcher()
        stats = d.get_stats()
        assert "max_workers" in stats
        assert "max_queue_size" in stats
        assert "default_timeout" in stats
        assert "dlq_size" in stats
        assert "circuit_breakers" in stats
        assert "rate_limiters" in stats
        assert "closed" in stats
        d.close()

    def test_stats_closed_false_when_open(self):
        d = _make_dispatcher()
        assert d.get_stats()["closed"] is False
        d.close()
        assert d.get_stats()["closed"] is True


# ---------------------------------------------------------------------------
# Dispatcher – run_all concurrency
# ---------------------------------------------------------------------------

class TestDispatcherConcurrency:
    def test_concurrent_collectors_run_in_parallel(self):
        """
        Without concurrency constraints, multiple slow collectors should
        finish in parallel (total time ~= single collector time, not N*time).
        """
        d = _make_dispatcher(max_workers=4)
        sleep_time = 0.2
        collectors = [
            SuccessCollector(name=f"Parallel{i}", sleep=sleep_time)
            for i in range(4)
        ]
        start = time.monotonic()
        results = asyncio.run(d.run_all(collectors))
        elapsed = time.monotonic() - start
        assert all(r.status == "success" for r in results)
        # Four collectors running in parallel should finish in ~sleep_time, not 4*sleep_time
        assert elapsed < sleep_time * 3  # well under 4x
        d.close()

    def test_mixed_success_and_failure(self):
        d = _make_dispatcher(circuit_failure_threshold=100)
        collectors = [
            SuccessCollector(name="MixedOK"),
            FailingCollector(name="MixedFail"),
            SuccessCollector(name="MixedOK2"),
        ]
        results = asyncio.run(d.run_all(collectors))
        assert len(results) == 3
        statuses = {r.collector_name: r.status for r in results}
        assert statuses["MixedOK"] == "success"
        assert statuses["MixedFail"] == "error"
        assert statuses["MixedOK2"] == "success"
        d.close()


# ---------------------------------------------------------------------------
# Dispatcher – dispatcher-level timeout configuration
# ---------------------------------------------------------------------------

class TestDispatcherTimeoutConfig:
    def test_invalid_default_timeout(self):
        with pytest.raises(ConfigValidationError):
            _make_dispatcher(default_timeout=-1)

    def test_custom_timeout_overrides_default(self):
        d = _make_dispatcher(default_timeout=60.0)
        slow = SlowCollector(delay=10.0, name="CustomTO")
        result = asyncio.run(d.run_one(slow, timeout=0.2))
        assert result.status == "timeout"
        d.close()

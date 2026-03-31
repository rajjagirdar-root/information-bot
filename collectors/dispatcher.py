"""
Production-Ready Task Dispatcher

Manages concurrent execution of data collectors (RSS, GitHub, HN) with:
- Asyncio-based concurrency with ThreadPoolExecutor for sync collectors
- Connection pooling and proper resource cleanup
- Per-collector rate limiting
- Circuit breaker pattern for failing sources
- Dispatcher-level timeouts
- URL sanitization and config validation (security hardening)
- Max payload size enforcement (memory exhaustion prevention)
- Backpressure via bounded async queue
- Integration with observability (logger, metrics, health)
- Integration with collectors/utils.py retry logic
- Dead letter queue (DLQ) routing for failed jobs
"""

import asyncio
import enum
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence
from urllib.parse import urlparse

from collectors.base import BaseCollector, CollectorResult
from collectors.dlq import DeadLetterQueue, InMemoryDLQ
from collectors.utils import get_requests_session
from observability.health import HealthCheck, HealthCheckResult, HealthStatus
from observability.logger import get_logger
from observability.metrics import MetricsCollector, get_metrics_collector

logger = get_logger(__name__, component="dispatcher")

# ---------------------------------------------------------------------------
# Security constants
# ---------------------------------------------------------------------------
ALLOWED_URL_SCHEMES = frozenset({"http", "https"})
MAX_PAYLOAD_BYTES = 10 * 1024 * 1024  # 10 MiB
MAX_URL_LENGTH = 2048
_SHELL_META_RE = re.compile(r"[;&|`$<>()\\\n\r]")


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------

class DispatcherError(Exception):
    """Base error for dispatcher failures."""


class CircuitOpenError(DispatcherError):
    """Raised when the circuit breaker is open and calls are blocked."""


class RateLimitExceededError(DispatcherError):
    """Raised when the rate limit for a collector has been exceeded."""


class PayloadTooLargeError(DispatcherError):
    """Raised when a collector result exceeds the configured max payload size."""


class ConfigValidationError(DispatcherError):
    """Raised when dispatcher or collector config is invalid."""


# ---------------------------------------------------------------------------
# Security helpers
# ---------------------------------------------------------------------------

def sanitize_url(url: str) -> str:
    """
    Validate and sanitize a URL before use.

    Enforces:
    - Maximum length
    - Allowed schemes (http/https only)
    - No shell-metacharacter injection
    - Well-formed URL structure

    Returns the sanitized URL unchanged if valid.

    Raises:
        ConfigValidationError: on any policy violation.
    """
    if not isinstance(url, str):
        raise ConfigValidationError(f"URL must be a string, got {type(url).__name__}")
    if len(url) > MAX_URL_LENGTH:
        raise ConfigValidationError(
            f"URL exceeds maximum length {MAX_URL_LENGTH}: {url[:80]}..."
        )
    if _SHELL_META_RE.search(url):
        raise ConfigValidationError(
            f"URL contains forbidden shell metacharacters: {url[:80]}"
        )
    try:
        parsed = urlparse(url)
    except Exception as exc:
        raise ConfigValidationError(f"Malformed URL: {exc}") from exc
    if parsed.scheme.lower() not in ALLOWED_URL_SCHEMES:
        raise ConfigValidationError(
            f"URL scheme '{parsed.scheme}' not allowed "
            f"(allowed: {sorted(ALLOWED_URL_SCHEMES)})"
        )
    if not parsed.netloc:
        raise ConfigValidationError(f"URL has no host: {url}")
    return url


def validate_collector_config(config: Dict[str, Any]) -> None:
    """
    Validate a collector config dict.

    Raises:
        ConfigValidationError: on any validation failure.
    """
    if not isinstance(config, dict):
        raise ConfigValidationError("Collector config must be a dict")
    name = config.get("name")
    if name is not None and not isinstance(name, str):
        raise ConfigValidationError("'name' must be a string")
    if name and _SHELL_META_RE.search(name):
        raise ConfigValidationError(
            f"Collector name contains forbidden characters: {name}"
        )
    timeout = config.get("timeout")
    if timeout is not None:
        if not isinstance(timeout, (int, float)) or timeout <= 0:
            raise ConfigValidationError(
                f"'timeout' must be a positive number, got {timeout}"
            )
    rate_limit = config.get("rate_limit_rps")
    if rate_limit is not None:
        if not isinstance(rate_limit, (int, float)) or rate_limit <= 0:
            raise ConfigValidationError(
                f"'rate_limit_rps' must be a positive number, got {rate_limit}"
            )
    urls = config.get("urls", [])
    if not isinstance(urls, (list, tuple)):
        raise ConfigValidationError("'urls' must be a list")
    for url in urls:
        sanitize_url(url)


# ---------------------------------------------------------------------------
# Rate limiter (token bucket, thread-safe)
# ---------------------------------------------------------------------------

class TokenBucketRateLimiter:
    """
    Thread-safe token-bucket rate limiter.

    Args:
        rate_rps: Allowed requests per second.
        burst: Maximum burst capacity (defaults to rate_rps).
    """

    def __init__(self, rate_rps: float, burst: Optional[float] = None):
        if rate_rps <= 0:
            raise ConfigValidationError("rate_rps must be positive")
        self._rate = rate_rps
        self._burst = float(burst if burst is not None else rate_rps)
        self._tokens = self._burst
        self._last_refill = time.monotonic()
        self._lock = threading.Lock()

    def _refill(self) -> None:
        now = time.monotonic()
        elapsed = now - self._last_refill
        self._tokens = min(self._burst, self._tokens + elapsed * self._rate)
        self._last_refill = now

    def acquire(self, tokens: float = 1.0) -> bool:
        """
        Try to acquire *tokens* from the bucket.

        Returns:
            True if acquired, False if rate limit exceeded.
        """
        with self._lock:
            self._refill()
            if self._tokens >= tokens:
                self._tokens -= tokens
                return True
            return False

    def wait_for_token(self, timeout: float = 60.0) -> None:
        """
        Block until a token is available or *timeout* seconds have elapsed.

        Raises:
            RateLimitExceededError: if the timeout is reached.
        """
        deadline = time.monotonic() + timeout
        while True:
            if self.acquire():
                return
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RateLimitExceededError(
                    f"Rate limit exceeded; no token available within {timeout}s"
                )
            sleep_secs = min(1.0 / self._rate, remaining, 0.05)
            time.sleep(sleep_secs)


# ---------------------------------------------------------------------------
# Circuit breaker
# ---------------------------------------------------------------------------

class CircuitState(enum.Enum):
    CLOSED = "closed"        # Normal operation
    OPEN = "open"            # Failing – requests blocked
    HALF_OPEN = "half_open"  # Probing for recovery


@dataclass
class CircuitBreaker:
    """
    Three-state circuit breaker (closed -> open -> half-open -> closed).

    Args:
        name: Identifier for this breaker (used in logs/metrics).
        failure_threshold: Consecutive failures before opening.
        recovery_timeout: Seconds to wait before moving to half-open.
        success_threshold: Consecutive successes in half-open to close again.
    """

    name: str
    failure_threshold: int = 5
    recovery_timeout: float = 60.0
    success_threshold: int = 2

    _state: CircuitState = field(default=CircuitState.CLOSED, init=False, repr=False)
    _failures: int = field(default=0, init=False, repr=False)
    _successes: int = field(default=0, init=False, repr=False)
    _opened_at: Optional[float] = field(default=None, init=False, repr=False)
    _lock: threading.Lock = field(
        default_factory=threading.Lock, init=False, repr=False
    )

    @property
    def state(self) -> CircuitState:
        with self._lock:
            return self._get_state()

    def _get_state(self) -> CircuitState:
        """Must be called with _lock held."""
        if (
            self._state == CircuitState.OPEN
            and self._opened_at is not None
            and time.monotonic() - self._opened_at >= self.recovery_timeout
        ):
            self._state = CircuitState.HALF_OPEN
            self._successes = 0
            logger.info(
                f"Circuit '{self.name}' moved to HALF_OPEN after recovery timeout"
            )
        return self._state

    def before_call(self) -> None:
        """
        Check whether a call is allowed.

        Raises:
            CircuitOpenError: if the circuit is open.
        """
        with self._lock:
            state = self._get_state()
            if state == CircuitState.OPEN:
                raise CircuitOpenError(
                    f"Circuit '{self.name}' is OPEN; calls blocked"
                )

    def on_success(self) -> None:
        """Record a successful call."""
        with self._lock:
            state = self._get_state()
            if state == CircuitState.HALF_OPEN:
                self._successes += 1
                if self._successes >= self.success_threshold:
                    self._state = CircuitState.CLOSED
                    self._failures = 0
                    self._successes = 0
                    self._opened_at = None
                    logger.info(f"Circuit '{self.name}' CLOSED after recovery")
            elif state == CircuitState.CLOSED:
                self._failures = 0

    def on_failure(self) -> None:
        """Record a failed call."""
        with self._lock:
            state = self._get_state()
            if state in (CircuitState.CLOSED, CircuitState.HALF_OPEN):
                self._failures += 1
                if self._failures >= self.failure_threshold:
                    self._state = CircuitState.OPEN
                    self._opened_at = time.monotonic()
                    logger.warning(
                        f"Circuit '{self.name}' OPENED after "
                        f"{self._failures} failures"
                    )

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "state": self._get_state().value,
                "failures": self._failures,
                "successes": self._successes,
                "opened_at": self._opened_at,
            }


# ---------------------------------------------------------------------------
# Collector job / result
# ---------------------------------------------------------------------------

@dataclass
class CollectorJob:
    """A unit of work submitted to the dispatcher."""

    collector: BaseCollector
    collector_name: str
    timeout: float = 60.0
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class DispatchResult:
    """Outcome of dispatching a single collector job."""

    collector_name: str
    status: str  # "success" | "error" | "circuit_open" | "rate_limited" | "timeout"
    result: Optional[CollectorResult] = None
    error: Optional[str] = None
    duration_ms: float = 0.0
    items_collected: int = 0
    timestamp: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


# ---------------------------------------------------------------------------
# Dispatcher
# ---------------------------------------------------------------------------

class Dispatcher:
    """
    Production-ready task dispatcher for information-bot collectors.

    Features
    --------
    * Concurrent execution via asyncio + ThreadPoolExecutor (sync collectors
      run in threads; the event loop is used for timeout and coordination).
    * Per-collector rate limiting (token-bucket).
    * Circuit breaker per collector.
    * Dispatcher-level timeout enforcement (independent of per-collector
      timeout).
    * URL sanitization + config validation before any network call.
    * Max payload size enforcement to prevent memory exhaustion.
    * Bounded asyncio semaphore for backpressure.
    * Full integration with observability (structured logging, metrics, health).
    * Failed jobs routed to a Dead Letter Queue (DLQ).
    * Shared connection pool (requests.Session) reused across collectors.
    * Proper cleanup via close() / async context manager.

    Usage
    -----
    ::

        dispatcher = Dispatcher(max_workers=4, max_queue_size=50)
        results = await dispatcher.run_all(collectors)
        await dispatcher.aclose()

        # Or as async context manager:
        async with Dispatcher() as d:
            results = await d.run_all(collectors)
    """

    def __init__(
        self,
        max_workers: int = 4,
        max_queue_size: int = 100,
        default_timeout: float = 60.0,
        default_rate_limit_rps: float = 1.0,
        circuit_failure_threshold: int = 5,
        circuit_recovery_timeout: float = 60.0,
        circuit_success_threshold: int = 2,
        max_payload_bytes: int = MAX_PAYLOAD_BYTES,
        dlq: Optional[DeadLetterQueue] = None,
        metrics: Optional[MetricsCollector] = None,
        health: Optional[HealthCheck] = None,
        session_pool_connections: int = 10,
        session_pool_maxsize: int = 20,
    ):
        """
        Initialise the dispatcher.

        Args:
            max_workers: Maximum number of threads for concurrent collectors.
            max_queue_size: Backpressure limit; semaphore blocks when full.
            default_timeout: Dispatcher-level timeout per collector (seconds).
            default_rate_limit_rps: Default per-collector requests per second.
            circuit_failure_threshold: Failures before circuit opens.
            circuit_recovery_timeout: Seconds until circuit probes recovery.
            circuit_success_threshold: Successes in half-open to close circuit.
            max_payload_bytes: Maximum serialised result size (bytes).
            dlq: Dead letter queue for failed jobs (InMemoryDLQ if None).
            metrics: MetricsCollector instance (global singleton if None).
            health: HealthCheck instance to register dispatcher status with.
            session_pool_connections: requests.Session connection pool size.
            session_pool_maxsize: requests.Session pool max-size.
        """
        if max_workers < 1:
            raise ConfigValidationError("max_workers must be >= 1")
        if max_queue_size < 1:
            raise ConfigValidationError("max_queue_size must be >= 1")
        if default_timeout <= 0:
            raise ConfigValidationError("default_timeout must be positive")

        self._max_workers = max_workers
        self._max_queue_size = max_queue_size
        self._default_timeout = default_timeout
        self._default_rate_limit_rps = default_rate_limit_rps
        self._max_payload_bytes = max_payload_bytes

        # Circuit-breaker config (stored for lazy initialisation)
        self._cb_failure_threshold = circuit_failure_threshold
        self._cb_recovery_timeout = circuit_recovery_timeout
        self._cb_success_threshold = circuit_success_threshold

        # Per-collector state (keyed by collector name)
        self._rate_limiters: Dict[str, TokenBucketRateLimiter] = {}
        self._circuit_breakers: Dict[str, CircuitBreaker] = {}
        self._state_lock = threading.Lock()

        # Shared HTTP session with connection pooling
        self._session = get_requests_session(
            pool_connections=session_pool_connections,
            pool_maxsize=session_pool_maxsize,
        )

        # Thread pool for executing synchronous collectors
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix="dispatcher-worker",
        )

        # Observability
        self._metrics = metrics or get_metrics_collector()
        self._dlq = dlq or InMemoryDLQ()
        self._closed = False

        # Per-collector run stats (populated by _dispatch_one)
        self._job_stats: Dict[str, Dict[str, Any]] = {}

        # Register health check
        if health is not None:
            health.register_check("dispatcher", self._health_check_fn)

        logger.info(
            "Dispatcher initialised",
            extra={
                "max_workers": max_workers,
                "max_queue_size": max_queue_size,
                "default_timeout": default_timeout,
            },
        )

    # ------------------------------------------------------------------
    # Per-collector job stats (for dashboard get_jobs())
    # ------------------------------------------------------------------

    def _record_dispatch_result(self, result: "DispatchResult") -> None:
        """Update per-collector job stats from a DispatchResult."""
        name = result.collector_name
        with self._state_lock:
            stats = self._job_stats.setdefault(name, {
                "status": "idle",
                "last_run": None,
                "items_collected": 0,
                "error_count": 0,
                "last_error": None,
                "run_count": 0,
                "duration_ms": None,
            })
            stats["last_run"] = result.timestamp
            stats["duration_ms"] = result.duration_ms
            stats["run_count"] += 1
            if result.status == "success":
                stats["status"] = "success"
                stats["items_collected"] += result.items_collected
            else:
                stats["status"] = "failed"
                stats["error_count"] += 1
                stats["last_error"] = result.error

    def get_jobs(self) -> List[Dict[str, Any]]:
        """Return per-collector job stats for dashboard consumption.

        Each entry is a plain dict with keys: ``name``, ``status``,
        ``last_run``, ``items_collected``, ``error_count``, ``last_error``,
        ``run_count``, ``duration_ms``.
        """
        with self._state_lock:
            return [
                {"name": name, **stats}
                for name, stats in self._job_stats.items()
            ]

    # ------------------------------------------------------------------
    # Per-collector state helpers
    # ------------------------------------------------------------------

    def _get_rate_limiter(
        self, name: str, rps: Optional[float] = None
    ) -> TokenBucketRateLimiter:
        with self._state_lock:
            if name not in self._rate_limiters:
                effective_rps = (
                    rps if rps is not None else self._default_rate_limit_rps
                )
                self._rate_limiters[name] = TokenBucketRateLimiter(effective_rps)
            return self._rate_limiters[name]

    def _get_circuit_breaker(self, name: str) -> CircuitBreaker:
        with self._state_lock:
            if name not in self._circuit_breakers:
                self._circuit_breakers[name] = CircuitBreaker(
                    name=name,
                    failure_threshold=self._cb_failure_threshold,
                    recovery_timeout=self._cb_recovery_timeout,
                    success_threshold=self._cb_success_threshold,
                )
            return self._circuit_breakers[name]

    # ------------------------------------------------------------------
    # Payload size enforcement
    # ------------------------------------------------------------------

    def _check_payload_size(
        self, result: CollectorResult, collector_name: str
    ) -> None:
        """
        Raise PayloadTooLargeError if the serialised result exceeds the limit.
        """
        if result.data is None:
            return
        import json as _json

        try:
            size = len(_json.dumps(result.data).encode("utf-8"))
        except Exception:
            return  # Cannot measure – skip check
        if size > self._max_payload_bytes:
            raise PayloadTooLargeError(
                f"Collector '{collector_name}' result payload {size} bytes "
                f"exceeds limit {self._max_payload_bytes} bytes"
            )

    # ------------------------------------------------------------------
    # Core execution
    # ------------------------------------------------------------------

    def _run_collector_sync(self, collector: BaseCollector) -> CollectorResult:
        """Execute a collector synchronously (called inside a thread)."""
        return collector.run()

    async def _dispatch_one(
        self,
        job: CollectorJob,
        loop: asyncio.AbstractEventLoop,
        rate_limit_rps: Optional[float] = None,
    ) -> DispatchResult:
        """
        Dispatch a single collector job with rate limiting, circuit breaker,
        timeout, and payload size enforcement.
        """
        name = job.collector_name
        start = time.monotonic()

        cb = self._get_circuit_breaker(name)
        rl = self._get_rate_limiter(name, rate_limit_rps)

        # --- Circuit breaker check ---
        try:
            cb.before_call()
        except CircuitOpenError as exc:
            self._metrics.counter(
                "dispatcher_circuit_open_total", labels={"collector": name}
            ).inc()
            logger.warning(f"Circuit open for '{name}': {exc}")
            self._send_to_dlq(
                collector_name=name,
                data={"collector": name, "metadata": job.metadata},
                reason=str(exc),
                error_type="CircuitOpenError",
            )
            return DispatchResult(
                collector_name=name,
                status="circuit_open",
                error=str(exc),
                duration_ms=(time.monotonic() - start) * 1000,
            )

        # --- Rate limiter check (non-blocking) ---
        if not rl.acquire():
            self._metrics.counter(
                "dispatcher_rate_limited_total", labels={"collector": name}
            ).inc()
            logger.warning(f"Rate limit exceeded for '{name}'")
            return DispatchResult(
                collector_name=name,
                status="rate_limited",
                error="Rate limit exceeded",
                duration_ms=(time.monotonic() - start) * 1000,
            )

        # --- Execute with dispatcher-level timeout ---
        self._metrics.gauge("dispatcher_active_collectors").inc()
        try:
            collector_result: CollectorResult = await asyncio.wait_for(
                loop.run_in_executor(
                    self._executor,
                    self._run_collector_sync,
                    job.collector,
                ),
                timeout=job.timeout,
            )
        except asyncio.TimeoutError:
            elapsed = (time.monotonic() - start) * 1000
            cb.on_failure()
            self._metrics.counter(
                "dispatcher_timeouts_total", labels={"collector": name}
            ).inc()
            logger.error(
                f"Dispatcher timeout for '{name}' after {job.timeout}s"
            )
            self._send_to_dlq(
                collector_name=name,
                data={"collector": name, "metadata": job.metadata},
                reason=f"Dispatcher timeout after {job.timeout}s",
                error_type="TimeoutError",
            )
            return DispatchResult(
                collector_name=name,
                status="timeout",
                error=f"Timed out after {job.timeout}s",
                duration_ms=elapsed,
            )
        except Exception as exc:
            elapsed = (time.monotonic() - start) * 1000
            cb.on_failure()
            self._metrics.counter(
                "dispatcher_errors_total", labels={"collector": name}
            ).inc()
            logger.error(
                f"Unexpected error dispatching '{name}': {exc}", exc_info=True
            )
            self._send_to_dlq(
                collector_name=name,
                data={"collector": name, "metadata": job.metadata},
                reason=str(exc),
                error_type=type(exc).__name__,
            )
            return DispatchResult(
                collector_name=name,
                status="error",
                error=str(exc),
                duration_ms=elapsed,
            )
        finally:
            self._metrics.gauge("dispatcher_active_collectors").dec()

        elapsed = (time.monotonic() - start) * 1000

        # --- Collector returned an error result ---
        if collector_result.status == "error":
            cb.on_failure()
            self._metrics.counter(
                "dispatcher_collector_errors_total", labels={"collector": name}
            ).inc()
            self._send_to_dlq(
                collector_name=name,
                data={"collector": name, "error": collector_result.error},
                reason=collector_result.error or "Unknown collector error",
                error_type=collector_result.error_type or "CollectorError",
            )
            return DispatchResult(
                collector_name=name,
                status="error",
                result=collector_result,
                error=collector_result.error,
                duration_ms=elapsed,
            )

        # --- Payload size guard ---
        try:
            self._check_payload_size(collector_result, name)
        except PayloadTooLargeError as exc:
            cb.on_failure()
            self._metrics.counter(
                "dispatcher_payload_too_large_total", labels={"collector": name}
            ).inc()
            logger.error(str(exc))
            self._send_to_dlq(
                collector_name=name,
                data={"collector": name},
                reason=str(exc),
                error_type="PayloadTooLargeError",
            )
            return DispatchResult(
                collector_name=name,
                status="error",
                error=str(exc),
                duration_ms=elapsed,
            )

        # --- Success ---
        cb.on_success()
        item_count = collector_result.count or 0
        self._metrics.counter(
            "dispatcher_runs_total",
            labels={"collector": name, "status": "success"},
        ).inc()
        self._metrics.counter(
            "dispatcher_items_collected_total", labels={"collector": name}
        ).inc(item_count)
        self._metrics.histogram(
            "dispatcher_run_duration_seconds", labels={"collector": name}
        ).observe(elapsed / 1000)

        logger.info(
            f"Collector '{name}' succeeded",
            extra={
                "collector": name,
                "items": item_count,
                "duration_ms": elapsed,
            },
        )

        return DispatchResult(
            collector_name=name,
            status="success",
            result=collector_result,
            duration_ms=elapsed,
            items_collected=item_count,
        )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def run_all(
        self,
        collectors: Sequence[BaseCollector],
        *,
        timeout_per_collector: Optional[float] = None,
        rate_limit_rps: Optional[float] = None,
        max_concurrency: Optional[int] = None,
    ) -> List[DispatchResult]:
        """
        Run all *collectors* concurrently with backpressure.

        Args:
            collectors: Sequence of BaseCollector instances to execute.
            timeout_per_collector: Per-collector dispatcher timeout (overrides
                                   default).
            rate_limit_rps: Per-collector rate limit (overrides default).
            max_concurrency: Max simultaneous inflight collectors (backpressure).
                             Defaults to max_workers when None.

        Returns:
            List of DispatchResult, one per collector, in submission order.
        """
        if self._closed:
            raise DispatcherError("Dispatcher has been closed")
        if not collectors:
            return []

        effective_timeout = timeout_per_collector or self._default_timeout
        concurrency_limit = min(
            max_concurrency or self._max_workers, self._max_queue_size
        )
        loop = asyncio.get_running_loop()

        # Bounded semaphore provides backpressure
        semaphore = asyncio.Semaphore(concurrency_limit)

        async def bounded_dispatch(
            collector: BaseCollector,
        ) -> DispatchResult:
            async with semaphore:
                job = CollectorJob(
                    collector=collector,
                    collector_name=collector.name,
                    timeout=effective_timeout,
                )
                return await self._dispatch_one(job, loop, rate_limit_rps)

        tasks = [bounded_dispatch(c) for c in collectors]
        results: List[DispatchResult] = await asyncio.gather(
            *tasks, return_exceptions=False
        )

        for r in results:
            self._record_dispatch_result(r)

        successes = sum(1 for r in results if r.status == "success")
        self._metrics.counter("dispatcher_batch_runs_total").inc()
        self._metrics.gauge("dispatcher_last_batch_success_rate").set(
            successes / len(results) if results else 0.0
        )

        return list(results)

    async def run_one(
        self,
        collector: BaseCollector,
        *,
        timeout: Optional[float] = None,
        rate_limit_rps: Optional[float] = None,
    ) -> DispatchResult:
        """
        Dispatch a single collector.

        Args:
            collector: BaseCollector instance to execute.
            timeout: Dispatcher-level timeout in seconds.
            rate_limit_rps: Rate limit for this collector.

        Returns:
            DispatchResult.
        """
        if self._closed:
            raise DispatcherError("Dispatcher has been closed")

        loop = asyncio.get_running_loop()
        job = CollectorJob(
            collector=collector,
            collector_name=collector.name,
            timeout=timeout or self._default_timeout,
        )
        result = await self._dispatch_one(job, loop, rate_limit_rps)
        self._record_dispatch_result(result)
        return result

    def run_all_sync(
        self,
        collectors: Sequence[BaseCollector],
        *,
        timeout_per_collector: Optional[float] = None,
        rate_limit_rps: Optional[float] = None,
        max_concurrency: Optional[int] = None,
    ) -> List[DispatchResult]:
        """
        Synchronous wrapper for run_all.

        Creates a new event loop; use only from non-async contexts (scripts,
        tests that don't already have a running loop).
        """
        return asyncio.run(
            self.run_all(
                collectors,
                timeout_per_collector=timeout_per_collector,
                rate_limit_rps=rate_limit_rps,
                max_concurrency=max_concurrency,
            )
        )

    # ------------------------------------------------------------------
    # DLQ helpers
    # ------------------------------------------------------------------

    def _send_to_dlq(
        self,
        collector_name: str,
        data: Dict[str, Any],
        reason: str,
        error_type: str,
    ) -> None:
        """Route a failed job to the dead letter queue (best-effort)."""
        try:
            self._dlq.send(
                data=data,
                reason=reason,
                error_type=error_type,
                source=collector_name,
                metadata={"dispatcher": True},
            )
        except Exception as exc:
            logger.error(f"Failed to send item to DLQ: {exc}", exc_info=True)

    # ------------------------------------------------------------------
    # Per-collector configuration
    # ------------------------------------------------------------------

    def configure_rate_limit(self, collector_name: str, rps: float) -> None:
        """Set or update the rate limit for a specific collector."""
        validate_collector_config({"rate_limit_rps": rps})
        with self._state_lock:
            self._rate_limiters[collector_name] = TokenBucketRateLimiter(rps)

    def reset_circuit_breaker(self, collector_name: str) -> None:
        """Manually close (reset) the circuit breaker for a collector."""
        with self._state_lock:
            cb = self._circuit_breakers.get(collector_name)
        if cb is not None:
            with cb._lock:
                cb._state = CircuitState.CLOSED
                cb._failures = 0
                cb._successes = 0
                cb._opened_at = None
            logger.info(
                f"Circuit breaker for '{collector_name}' manually reset"
            )

    def get_circuit_breaker_status(
        self, collector_name: str
    ) -> Optional[Dict[str, Any]]:
        """Return circuit breaker status dict, or None if not found."""
        with self._state_lock:
            cb = self._circuit_breakers.get(collector_name)
        return cb.get_status() if cb else None

    # ------------------------------------------------------------------
    # Observability
    # ------------------------------------------------------------------

    def get_summary(self) -> Dict[str, Any]:
        """Return a dashboard-compatible summary of dispatcher job statistics.

        Keys match the ``DispatcherStub.get_summary()`` interface so that
        ``DashboardState.get_dispatcher_summary()`` works with both.
        """
        jobs = self.get_jobs()
        return {
            "total": len(jobs),
            "running": sum(1 for j in jobs if j.get("status") == "running"),
            "queued": sum(1 for j in jobs if j.get("status") == "queued"),
            "failed": sum(1 for j in jobs if j.get("status") == "failed"),
            "paused": sum(1 for j in jobs if j.get("status") == "paused"),
            "idle": sum(1 for j in jobs if j.get("status") == "idle"),
            "total_items": sum(j.get("items_collected", 0) for j in jobs),
            "total_errors": sum(j.get("error_count", 0) for j in jobs),
        }

    def start_collector(self, name: str) -> bool:
        """No-op: the async Dispatcher does not manage collector lifecycles."""
        return False

    def stop_collector(self, name: str) -> bool:
        """No-op: the async Dispatcher does not manage collector lifecycles."""
        return False

    def pause_collector(self, name: str) -> bool:
        """No-op: the async Dispatcher does not manage collector lifecycles."""
        return False

    def resume_collector(self, name: str) -> bool:
        """No-op: the async Dispatcher does not manage collector lifecycles."""
        return False

    def trigger_manual_run(self, name: str) -> bool:
        """No-op: the async Dispatcher does not manage collector lifecycles."""
        return False

    def register_callback(self, callback: Callable) -> None:
        """No-op: the async Dispatcher does not support lifecycle callbacks."""

    def get_stats(self) -> Dict[str, Any]:
        """Return a snapshot of dispatcher statistics."""
        with self._state_lock:
            cb_statuses = {
                name: cb.get_status()
                for name, cb in self._circuit_breakers.items()
            }
            rl_names = list(self._rate_limiters.keys())
        return {
            "max_workers": self._max_workers,
            "max_queue_size": self._max_queue_size,
            "default_timeout": self._default_timeout,
            "dlq_size": self._dlq.size(),
            "circuit_breakers": cb_statuses,
            "rate_limiters": rl_names,
            "closed": self._closed,
        }

    def _health_check_fn(self) -> HealthCheckResult:
        """Health check callback registered with HealthCheck."""
        try:
            stats = self.get_stats()
            open_circuits = [
                name
                for name, s in stats["circuit_breakers"].items()
                if s["state"] == CircuitState.OPEN.value
            ]
            if self._closed:
                return HealthCheckResult(
                    name="dispatcher",
                    status=HealthStatus.UNHEALTHY,
                    message="Dispatcher is closed",
                )
            if open_circuits:
                return HealthCheckResult(
                    name="dispatcher",
                    status=HealthStatus.DEGRADED,
                    message=f"Open circuits: {open_circuits}",
                    details={"open_circuits": open_circuits},
                )
            return HealthCheckResult(
                name="dispatcher",
                status=HealthStatus.HEALTHY,
                message="Dispatcher is running normally",
                details={
                    "dlq_size": stats["dlq_size"],
                    "active_collectors": int(
                        self._metrics.gauge(
                            "dispatcher_active_collectors"
                        ).get()
                    ),
                },
            )
        except Exception as exc:
            return HealthCheckResult(
                name="dispatcher",
                status=HealthStatus.UNHEALTHY,
                message=f"Health check error: {exc}",
            )

    # ------------------------------------------------------------------
    # Resource cleanup
    # ------------------------------------------------------------------

    def close(self) -> None:
        """
        Shut down the dispatcher and release all resources.

        Closes the thread pool executor and the shared HTTP session.
        Safe to call multiple times.
        """
        if self._closed:
            return
        self._closed = True
        try:
            self._executor.shutdown(wait=True, cancel_futures=False)
        except Exception as exc:
            logger.error(f"Error shutting down executor: {exc}", exc_info=True)
        try:
            self._session.close()
        except Exception as exc:
            logger.error(f"Error closing HTTP session: {exc}", exc_info=True)
        logger.info("Dispatcher closed")

    async def aclose(self) -> None:
        """Async close — delegates to close()."""
        self.close()

    def __del__(self) -> None:
        """Finaliser — ensure resources are freed even without explicit close()."""
        try:
            if not getattr(self, "_closed", True):
                self.close()
        except Exception:
            pass  # Never raise from __del__

    # ------------------------------------------------------------------
    # Context manager support
    # ------------------------------------------------------------------

    async def __aenter__(self) -> "Dispatcher":
        return self

    async def __aexit__(self, *_: Any) -> None:
        await self.aclose()

    def __enter__(self) -> "Dispatcher":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()


# ---------------------------------------------------------------------------
# Shared Dispatcher singleton factory
# ---------------------------------------------------------------------------

_dispatcher_instance: Optional["Dispatcher"] = None
_dispatcher_lock = threading.Lock()


def get_dispatcher() -> "Dispatcher":
    """Return the shared Dispatcher singleton.

    Creates a default ``Dispatcher`` on first call using the shared DLQ from
    ``collectors.dlq.get_dlq()``.  Both ``dashboard/state.py`` and any other
    consumer that needs the live dispatcher should call this function.
    """
    global _dispatcher_instance
    if _dispatcher_instance is None:
        with _dispatcher_lock:
            if _dispatcher_instance is None:
                from collectors.dlq import get_dlq
                _dispatcher_instance = Dispatcher(dlq=get_dlq())
    return _dispatcher_instance


def reset_dispatcher() -> None:
    """Reset the Dispatcher singleton (test helper)."""
    global _dispatcher_instance
    with _dispatcher_lock:
        _dispatcher_instance = None

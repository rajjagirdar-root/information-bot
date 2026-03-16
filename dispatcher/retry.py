"""
Retry Logic for the Task Dispatcher

Provides per-task retry state tracking and the backoff calculation used
by the executor.  Intentionally separate from collectors/utils.py so the
dispatcher can have its own retry bookkeeping without touching existing code.
"""

import logging
import time
from typing import Callable, Optional, TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")


class RetryState:
    """
    Tracks retry attempts for a single task.

    Usage:
        state = RetryState(max_retries=3, backoff_factor=0.5)
        while state.should_retry():
            state.sleep()          # waits appropriate backoff duration
            result = try_operation()
            if success:
                break
            state.record_failure()
    """

    def __init__(self, max_retries: int = 3, backoff_factor: float = 0.5):
        self.max_retries = max_retries
        self.backoff_factor = backoff_factor
        self.attempts = 0
        self._last_error: Optional[Exception] = None

    @property
    def exhausted(self) -> bool:
        """True when no more retries are available."""
        return self.attempts > self.max_retries

    def should_retry(self) -> bool:
        """True if another attempt is allowed."""
        return self.attempts <= self.max_retries

    def record_failure(self, error: Optional[Exception] = None) -> None:
        """Increment attempt counter and store the triggering error."""
        self.attempts += 1
        self._last_error = error

    def backoff_seconds(self) -> float:
        """Return the wait time before the next attempt."""
        if self.attempts == 0:
            return 0.0
        return self.backoff_factor * (2 ** (self.attempts - 1))

    def sleep(self) -> None:
        """Block for the appropriate backoff duration."""
        delay = self.backoff_seconds()
        if delay > 0:
            logger.debug(
                "Retry backoff: waiting %.2f seconds (attempt %d/%d)",
                delay,
                self.attempts,
                self.max_retries,
            )
            time.sleep(delay)

    @property
    def last_error(self) -> Optional[Exception]:
        return self._last_error


def with_retry(
    fn: Callable[[], T],
    max_retries: int = 3,
    backoff_factor: float = 0.5,
    retryable_exceptions: tuple = (Exception,),
) -> T:
    """
    Call *fn* up to ``max_retries + 1`` times, backing off on each failure.

    Args:
        fn: Zero-argument callable to invoke.
        max_retries: How many additional attempts after the first failure.
        backoff_factor: Controls wait time: factor * 2^(attempt-1) seconds.
        retryable_exceptions: Only retry on these exception types.

    Returns:
        The return value of *fn* on success.

    Raises:
        The last exception raised by *fn* once retries are exhausted.
    """
    state = RetryState(max_retries=max_retries, backoff_factor=backoff_factor)
    last_exc: Optional[Exception] = None

    while state.should_retry():
        if state.attempts > 0:
            state.sleep()
        try:
            return fn()
        except retryable_exceptions as exc:
            last_exc = exc
            state.record_failure(exc)
            logger.warning(
                "Attempt %d/%d failed: %s",
                state.attempts,
                max_retries + 1,
                exc,
            )

    assert last_exc is not None
    raise last_exc

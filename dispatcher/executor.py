"""
Task Executor

Responsible for running a single collector task with:
- Timeout enforcement (via threading.Timer / concurrent.futures)
- Retry loop with exponential backoff
- Dead-letter queue integration on final failure
- Structured TaskResult output

Designed to be called by the Dispatcher (or directly for unit testing).
"""

import concurrent.futures
import logging
import traceback
from datetime import datetime, timezone
from typing import Optional

from collectors.base import BaseCollector, CollectorResult
from collectors.dlq import DeadLetterQueue, InMemoryDLQ

from .models import Task, TaskResult, TaskStatus
from .retry import RetryState

logger = logging.getLogger(__name__)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _ms_since(started_at: str) -> float:
    start = datetime.fromisoformat(started_at)
    now = datetime.now(timezone.utc)
    if start.tzinfo is None:
        now = datetime.utcnow()
    return (now - start).total_seconds() * 1000


class TaskExecutor:
    """
    Executes a Task by instantiating its collector and calling run().

    Features
    --------
    - Per-run timeout (thread-pool based)
    - Retry loop with configurable backoff
    - DLQ on final failure / timeout
    - Returns a TaskResult describing every run
    """

    def __init__(self, dlq: Optional[DeadLetterQueue] = None):
        """
        Args:
            dlq: Dead-letter queue to receive tasks that exhaust retries.
                 Defaults to an in-memory DLQ.
        """
        self.dlq = dlq if dlq is not None else InMemoryDLQ()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def execute(self, task: Task) -> TaskResult:
        """
        Run *task* respecting its retry and timeout configuration.

        Returns:
            A TaskResult with the final status.
        """
        if not task.enabled:
            return TaskResult(
                task_name=task.name,
                status=TaskStatus.SKIPPED,
                started_at=_now_iso(),
                finished_at=_now_iso(),
                duration_ms=0.0,
            )

        state = RetryState(
            max_retries=task.max_retries,
            backoff_factor=task.backoff_factor,
        )
        result: Optional[TaskResult] = None

        while state.should_retry():
            attempt = state.attempts + 1
            if state.attempts > 0:
                logger.info(
                    "Task '%s' retry %d/%d (backoff %.2fs)",
                    task.name,
                    state.attempts,
                    task.max_retries,
                    state.backoff_seconds(),
                )
                state.sleep()

            result = self._run_once(task, attempt=attempt)

            if result.status == TaskStatus.SUCCESS:
                return result

            state.record_failure()
            if not state.exhausted:
                result.status = TaskStatus.RETRYING

        # All attempts exhausted — send to DLQ
        assert result is not None
        result.status = TaskStatus.DEAD
        self._send_to_dlq(task, result)
        return result

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _run_once(self, task: Task, attempt: int = 1) -> TaskResult:
        """
        Instantiate the collector and call run() inside a timeout guard.

        Returns:
            TaskResult with SUCCESS, FAILED, or TIMEOUT status.
        """
        started_at = _now_iso()
        task_result = TaskResult(
            task_name=task.name,
            status=TaskStatus.RUNNING,
            started_at=started_at,
            attempt=attempt,
        )

        try:
            collector = self._build_collector(task)
        except Exception as exc:
            task_result.status = TaskStatus.FAILED
            task_result.error = f"Failed to instantiate collector: {exc}"
            task_result.error_type = type(exc).__name__
            task_result.finished_at = _now_iso()
            task_result.duration_ms = _ms_since(started_at)
            return task_result

        try:
            collector_result = self._run_with_timeout(collector, task.timeout)
        except TimeoutError:
            task_result.status = TaskStatus.TIMEOUT
            task_result.error = (
                f"Task '{task.name}' exceeded timeout of {task.timeout}s"
            )
            task_result.error_type = "TimeoutError"
            task_result.finished_at = _now_iso()
            task_result.duration_ms = _ms_since(started_at)
            logger.error(task_result.error)
            return task_result
        except Exception as exc:
            task_result.status = TaskStatus.FAILED
            task_result.error = str(exc)
            task_result.error_type = type(exc).__name__
            task_result.finished_at = _now_iso()
            task_result.duration_ms = _ms_since(started_at)
            logger.error(
                "Task '%s' attempt %d failed: %s", task.name, attempt, exc
            )
            return task_result

        task_result.finished_at = _now_iso()
        task_result.duration_ms = _ms_since(started_at)
        task_result.collector_result = collector_result

        if collector_result.status == "success":
            task_result.status = TaskStatus.SUCCESS
            logger.info(
                "Task '%s' succeeded: %d items collected",
                task.name,
                collector_result.count or 0,
            )
        else:
            task_result.status = TaskStatus.FAILED
            task_result.error = collector_result.error
            task_result.error_type = collector_result.error_type
            logger.warning(
                "Task '%s' collector reported error: %s",
                task.name,
                collector_result.error,
            )

        return task_result

    def _build_collector(self, task: Task) -> BaseCollector:
        """Instantiate the collector class for *task*."""
        cls = task.collector_class
        if isinstance(cls, str):
            # Dotted import path e.g. "collectors.hn.HackerNewsCollector"
            module_path, _, class_name = cls.rpartition(".")
            import importlib
            module = importlib.import_module(module_path)
            cls = getattr(module, class_name)
        return cls(**task.collector_kwargs)

    def _run_with_timeout(
        self, collector: BaseCollector, timeout: float
    ) -> CollectorResult:
        """
        Run collector.run() in a thread pool, raising TimeoutError if it
        takes longer than *timeout* seconds.
        """
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        future = pool.submit(collector.run)
        try:
            result = future.result(timeout=timeout)
            pool.shutdown(wait=False)
            return result
        except concurrent.futures.TimeoutError:
            future.cancel()
            pool.shutdown(wait=False)
            raise TimeoutError(
                f"Collector did not complete within {timeout}s"
            )

    def _send_to_dlq(self, task: Task, result: TaskResult) -> None:
        """Forward a permanently-failed task result to the DLQ."""
        dlq_data = {
            "task": {
                "name": task.name,
                "schedule_interval": task.schedule_interval,
                "timeout": task.timeout,
                "max_retries": task.max_retries,
                "metadata": task.metadata,
            },
            "last_result": result.to_dict(),
        }
        item_id = self.dlq.send(
            data=dlq_data,
            reason=result.error or "Task exhausted retries",
            error_type=result.error_type or "Unknown",
            source=task.name,
            metadata={"attempts": result.attempt, "task_name": task.name},
            max_retries=0,  # already exhausted at dispatcher level
        )
        logger.error(
            "Task '%s' sent to DLQ after %d attempts (DLQ id=%s)",
            task.name,
            result.attempt,
            item_id,
        )

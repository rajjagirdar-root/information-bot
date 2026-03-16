"""
Task Dispatcher

The main coordinator that ties together:
- TaskScheduler (determines what's due)
- TaskExecutor  (runs collectors with timeout + retry)
- DeadLetterQueue (receives permanently-failed tasks)
- DispatcherStats (aggregated metrics)

Supports both synchronous (blocking) and non-blocking run modes.

Usage (blocking):
    dispatcher = Dispatcher()
    dispatcher.register(task1)
    dispatcher.register(task2)
    dispatcher.run(until=lambda: False, poll_interval=1)

Usage (manual / test):
    dispatcher = Dispatcher()
    dispatcher.register(task)
    results = dispatcher.dispatch_due()   # run tasks that are due right now
"""

import logging
import threading
import time
from typing import Callable, Dict, List, Optional

from collectors.dlq import DeadLetterQueue, InMemoryDLQ

from .executor import TaskExecutor
from .models import DispatcherStats, Task, TaskResult, TaskStatus
from .scheduler import TaskScheduler

logger = logging.getLogger(__name__)


class Dispatcher:
    """
    Production-ready task dispatcher for the information-bot.

    Coordinates multiple collectors, handles scheduling, retries, and
    dead-letter queue (DLQ) routing.

    Thread safety
    -------------
    ``dispatch_due`` and ``run_once`` acquire a per-task lock so the same
    task is never executed concurrently by two threads.

    Parameters
    ----------
    dlq:
        Dead-letter queue backend.  Defaults to ``InMemoryDLQ``.
    poll_interval:
        How often (seconds) the background thread checks for due tasks.
    max_concurrent:
        Maximum number of tasks that may run concurrently when using
        ``run_concurrent``.  Set to 1 for strictly serial execution.
    """

    def __init__(
        self,
        dlq: Optional[DeadLetterQueue] = None,
        poll_interval: float = 1.0,
        max_concurrent: int = 4,
    ):
        self._dlq = dlq if dlq is not None else InMemoryDLQ()
        self._executor = TaskExecutor(dlq=self._dlq)
        self._scheduler = TaskScheduler()
        self._stats = DispatcherStats()
        self._poll_interval = poll_interval
        self._max_concurrent = max_concurrent
        self._task_locks: Dict[str, threading.Lock] = {}
        self._running = False
        self._run_history: List[TaskResult] = []

    # ------------------------------------------------------------------
    # Task registration
    # ------------------------------------------------------------------

    def register(self, task: Task) -> None:
        """Register a task with the dispatcher."""
        self._scheduler.register(task)
        self._task_locks[task.name] = threading.Lock()
        self._stats.active_tasks = len(self._scheduler.task_names())
        logger.info("Dispatcher: registered task '%s'", task.name)

    def unregister(self, task_name: str) -> bool:
        """Remove a task from the dispatcher.  Returns True if found."""
        removed = self._scheduler.unregister(task_name)
        if removed:
            self._task_locks.pop(task_name, None)
            self._stats.active_tasks = len(self._scheduler.task_names())
        return removed

    def update_task(self, task: Task) -> None:
        """Replace a task's configuration (e.g. new schedule / timeout)."""
        self._scheduler.update(task)
        if task.name not in self._task_locks:
            self._task_locks[task.name] = threading.Lock()

    # ------------------------------------------------------------------
    # Dispatch
    # ------------------------------------------------------------------

    def dispatch_due(self) -> List[TaskResult]:
        """
        Dispatch all tasks that are currently due.

        This is the primary entry-point for callers that manage their own
        event loop.  Returns the list of TaskResults for this batch.
        """
        due_tasks = self._scheduler.tick()
        results: List[TaskResult] = []

        for task in due_tasks:
            result = self._dispatch_one(task)
            results.append(result)

        return results

    def run_once(self, task_name: str) -> TaskResult:
        """
        Immediately run a specific task by name, regardless of schedule.

        Useful for CLI-triggered manual runs.

        Raises:
            KeyError: If no task with that name is registered.
        """
        task = self._scheduler.get_task(task_name)
        if task is None:
            raise KeyError(f"No task registered with name '{task_name}'")
        return self._dispatch_one(task)

    def dispatch_concurrent(self) -> List[TaskResult]:
        """
        Dispatch all due tasks concurrently up to *max_concurrent* threads.

        Returns results in completion order.
        """
        import concurrent.futures

        due_tasks = self._scheduler.tick()
        if not due_tasks:
            return []

        results: List[TaskResult] = []
        with concurrent.futures.ThreadPoolExecutor(
            max_workers=self._max_concurrent
        ) as pool:
            futures = {pool.submit(self._dispatch_one, t): t for t in due_tasks}
            for future in concurrent.futures.as_completed(futures):
                try:
                    results.append(future.result())
                except Exception as exc:
                    task = futures[future]
                    logger.error(
                        "Unexpected error dispatching '%s': %s", task.name, exc
                    )

        return results

    # ------------------------------------------------------------------
    # Blocking run loop
    # ------------------------------------------------------------------

    def run(
        self,
        until: Optional[Callable[[], bool]] = None,
        poll_interval: Optional[float] = None,
        concurrent: bool = False,
    ) -> None:
        """
        Block and dispatch tasks on their schedule until *until* returns True.

        Args:
            until: Callable that returns True when the loop should stop.
                   Defaults to running forever (until KeyboardInterrupt).
            poll_interval: Override the instance-level poll interval.
            concurrent: If True, dispatch due tasks concurrently.
        """
        interval = poll_interval if poll_interval is not None else self._poll_interval
        dispatch_fn = self.dispatch_concurrent if concurrent else self.dispatch_due
        self._running = True

        logger.info(
            "Dispatcher starting (poll=%.1fs, concurrent=%s)", interval, concurrent
        )
        try:
            while self._running:
                if until is not None and until():
                    break
                dispatch_fn()
                time.sleep(interval)
        except KeyboardInterrupt:
            logger.info("Dispatcher interrupted by KeyboardInterrupt")
        finally:
            self._running = False
            logger.info("Dispatcher stopped")

    def stop(self) -> None:
        """Signal the blocking run loop to stop after the current poll."""
        self._running = False

    # ------------------------------------------------------------------
    # Introspection
    # ------------------------------------------------------------------

    @property
    def stats(self) -> DispatcherStats:
        """Return a snapshot of current dispatcher statistics."""
        return self._stats

    @property
    def dlq(self) -> DeadLetterQueue:
        """The underlying dead-letter queue."""
        return self._dlq

    def history(self, limit: Optional[int] = None) -> List[TaskResult]:
        """Return recent run history, newest first."""
        results = list(reversed(self._run_history))
        if limit:
            results = results[:limit]
        return results

    def task_names(self) -> List[str]:
        """Return the names of all registered tasks."""
        return self._scheduler.task_names()

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _dispatch_one(self, task: Task) -> TaskResult:
        """
        Execute *task* with a per-task lock to prevent concurrent runs.

        Updates stats and history as a side-effect.
        """
        lock = self._task_locks.get(task.name, threading.Lock())
        if not lock.acquire(blocking=False):
            logger.warning(
                "Task '%s' is already running — skipping concurrent dispatch",
                task.name,
            )
            return TaskResult(
                task_name=task.name,
                status=TaskStatus.SKIPPED,
                error="Task already running",
            )

        try:
            result = self._executor.execute(task)
        except Exception as exc:
            logger.exception("Unexpected error executing task '%s'", task.name)
            result = TaskResult(
                task_name=task.name,
                status=TaskStatus.FAILED,
                error=str(exc),
                error_type=type(exc).__name__,
            )
        finally:
            lock.release()

        self._record_result(result)
        return result

    def _record_result(self, result: TaskResult) -> None:
        """Update stats and history with a completed TaskResult."""
        self._stats.total_runs += 1
        self._run_history.append(result)

        if result.status == TaskStatus.SUCCESS:
            self._stats.successful_runs += 1
        elif result.status == TaskStatus.TIMEOUT:
            self._stats.timeout_runs += 1
            self._stats.failed_runs += 1
        elif result.status == TaskStatus.DEAD:
            self._stats.dead_letter_count += 1
            self._stats.failed_runs += 1
        elif result.status == TaskStatus.FAILED:
            self._stats.failed_runs += 1

"""
Task Scheduler

Tracks when each Task is next due to run.  Intentionally simple and
dependency-free — uses wall-clock time so it can be driven by any event
loop or polling strategy.

Usage
-----
    scheduler = TaskScheduler()
    scheduler.register(task)           # add a task
    scheduler.tick()                   # returns list[Task] that are due now
    scheduler.record_run(task.name)    # call after executing a task
"""

import logging
import time
from datetime import datetime, timezone
from typing import Dict, List, Optional

from .models import Task

logger = logging.getLogger(__name__)


class ScheduledTask:
    """Internal state tracked by the scheduler for each registered Task."""

    def __init__(self, task: Task):
        self.task = task
        self.next_run: Optional[float] = None  # Unix epoch seconds
        self.last_run: Optional[float] = None
        self.run_count: int = 0

        # Schedule immediately if there is an interval
        if task.schedule_interval is not None:
            self.next_run = time.time()

    def is_due(self) -> bool:
        """Return True if the task should be dispatched right now."""
        if not self.task.enabled:
            return False
        if self.next_run is None:
            return False
        return time.time() >= self.next_run

    def advance(self) -> None:
        """
        Move *next_run* forward by one interval after a successful dispatch.
        """
        self.last_run = time.time()
        self.run_count += 1
        if self.task.schedule_interval is not None:
            self.next_run = self.last_run + self.task.schedule_interval
        else:
            self.next_run = None  # run-once tasks never re-queue


class TaskScheduler:
    """
    Lightweight scheduler that tracks task due-times without external deps.

    Typical integration:

        scheduler = TaskScheduler()
        for task in my_tasks:
            scheduler.register(task)

        while running:
            due = scheduler.tick()
            for task in due:
                result = executor.execute(task)
                # scheduler.record_run is called inside tick() already
            time.sleep(1)
    """

    def __init__(self):
        self._tasks: Dict[str, ScheduledTask] = {}

    # ------------------------------------------------------------------
    # Registration
    # ------------------------------------------------------------------

    def register(self, task: Task) -> None:
        """Add a task to the scheduler.  Idempotent — re-registration is a no-op."""
        if task.name in self._tasks:
            logger.debug("Task '%s' already registered; skipping", task.name)
            return
        self._tasks[task.name] = ScheduledTask(task)
        logger.info(
            "Registered task '%s' (interval=%s)",
            task.name,
            task.schedule_interval,
        )

    def unregister(self, task_name: str) -> bool:
        """Remove a task from the scheduler.  Returns True if it was found."""
        if task_name in self._tasks:
            del self._tasks[task_name]
            return True
        return False

    def update(self, task: Task) -> None:
        """Replace the Task configuration for an existing registration."""
        if task.name not in self._tasks:
            self.register(task)
            return
        scheduled = self._tasks[task.name]
        scheduled.task = task
        # Reschedule immediately if newly enabled / interval changed
        if task.schedule_interval is not None and scheduled.next_run is None:
            scheduled.next_run = time.time()

    # ------------------------------------------------------------------
    # Tick / query
    # ------------------------------------------------------------------

    def tick(self) -> List[Task]:
        """
        Return all tasks that are currently due.

        Advances their next-run time as a side-effect so they are not
        returned again until the interval has elapsed.
        """
        due: List[Task] = []
        for name, scheduled in list(self._tasks.items()):
            if scheduled.is_due():
                due.append(scheduled.task)
                scheduled.advance()
        return due

    def record_run(self, task_name: str) -> None:
        """
        Manually mark a task as having just run.

        This is a convenience for callers that drive the schedule
        externally and want to advance the clock without calling tick().
        """
        if task_name in self._tasks:
            self._tasks[task_name].advance()

    # ------------------------------------------------------------------
    # Inspection
    # ------------------------------------------------------------------

    def next_run_time(self, task_name: str) -> Optional[float]:
        """Return the Unix timestamp of the next scheduled run, or None."""
        st = self._tasks.get(task_name)
        return st.next_run if st else None

    def task_names(self) -> List[str]:
        """Return the names of all registered tasks."""
        return list(self._tasks.keys())

    def get_task(self, task_name: str) -> Optional[Task]:
        """Retrieve the Task object for *task_name*, or None."""
        st = self._tasks.get(task_name)
        return st.task if st else None

    def run_counts(self) -> Dict[str, int]:
        """Return {task_name: run_count} for all registered tasks."""
        return {name: st.run_count for name, st in self._tasks.items()}

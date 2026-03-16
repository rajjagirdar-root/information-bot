"""
Task Dispatcher Package

Provides a production-ready task dispatcher that coordinates multiple
collectors, handles scheduling, retries, and dead-letter queue (DLQ).

Public API
----------
    from dispatcher import Dispatcher, Task, TaskResult, TaskStatus
    from dispatcher import TaskExecutor, TaskScheduler
"""

from .dispatcher import Dispatcher
from .executor import TaskExecutor
from .models import DispatcherStats, Task, TaskResult, TaskStatus
from .retry import RetryState, with_retry
from .scheduler import TaskScheduler

__all__ = [
    "Dispatcher",
    "DispatcherStats",
    "Task",
    "TaskExecutor",
    "TaskResult",
    "TaskScheduler",
    "TaskStatus",
    "RetryState",
    "with_retry",
]

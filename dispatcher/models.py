"""
Task Dispatcher Models

Defines the core data structures for the task dispatcher:
- TaskStatus: enum for task lifecycle states
- Task: configuration for a collector task
- TaskResult: outcome of a single task execution
- DispatcherStats: aggregated dispatcher metrics
"""

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional


class TaskStatus(str, Enum):
    """Lifecycle states for a dispatcher task."""

    PENDING = "pending"
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"
    RETRYING = "retrying"
    DEAD = "dead"  # exhausted all retries -> sent to DLQ
    TIMEOUT = "timeout"
    SKIPPED = "skipped"


@dataclass
class Task:
    """
    Configuration for a collector task managed by the dispatcher.

    Attributes:
        name: Unique task identifier
        collector_class: Dotted-path or class reference to the BaseCollector subclass
        schedule_interval: Seconds between runs (None = run once / manual)
        timeout: Maximum seconds a single run may take
        max_retries: Maximum retry attempts before sending to DLQ
        backoff_factor: Exponential-backoff factor between retries
        enabled: If False the task is never dispatched
        collector_kwargs: Extra kwargs forwarded to the collector constructor
        metadata: Arbitrary user metadata attached to the task
    """

    name: str
    collector_class: Any  # Type or dotted import path str
    schedule_interval: Optional[float] = None
    timeout: float = 60.0
    max_retries: int = 3
    backoff_factor: float = 0.5
    enabled: bool = True
    collector_kwargs: Dict[str, Any] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class TaskResult:
    """
    Outcome of a single task execution.

    Attributes:
        task_name: Name of the Task that was run
        run_id: Unique identifier for this specific run
        status: Final TaskStatus of the run
        started_at: ISO-8601 timestamp when execution started
        finished_at: ISO-8601 timestamp when execution finished (or None)
        duration_ms: Wall-clock duration in milliseconds (or None)
        attempt: Which attempt this was (1-based)
        collector_result: Raw CollectorResult returned by the collector (if any)
        error: Error message (if the run failed)
        error_type: Exception class name (if the run failed)
    """

    task_name: str
    run_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    status: TaskStatus = TaskStatus.PENDING
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    duration_ms: Optional[float] = None
    attempt: int = 1
    collector_result: Optional[Any] = None
    error: Optional[str] = None
    error_type: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        """Serialize to a plain dictionary."""
        return {
            "task_name": self.task_name,
            "run_id": self.run_id,
            "status": self.status.value if isinstance(self.status, TaskStatus) else self.status,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "duration_ms": self.duration_ms,
            "attempt": self.attempt,
            "error": self.error,
            "error_type": self.error_type,
        }


@dataclass
class DispatcherStats:
    """Aggregated statistics for a running dispatcher."""

    total_runs: int = 0
    successful_runs: int = 0
    failed_runs: int = 0
    timeout_runs: int = 0
    dead_letter_count: int = 0
    active_tasks: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "total_runs": self.total_runs,
            "successful_runs": self.successful_runs,
            "failed_runs": self.failed_runs,
            "timeout_runs": self.timeout_runs,
            "dead_letter_count": self.dead_letter_count,
            "active_tasks": self.active_tasks,
        }

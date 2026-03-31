"""
Dispatcher stub for dashboard integration.

Auto-detects the real dispatcher (collectors/dispatcher.py) if available and
uses it; otherwise falls back to the built-in stub so the dashboard works
before the dispatcher PR is merged.

Public API (unchanged):
    get_dispatcher() -> dispatcher instance
    JobStatus        -> Enum of job states
    CollectorJob     -> dataclass for job info
"""

import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Dict, List, Optional


class JobStatus(Enum):
    IDLE = "idle"
    RUNNING = "running"
    QUEUED = "queued"
    PAUSED = "paused"
    FAILED = "failed"
    SUCCESS = "success"


@dataclass
class CollectorJob:
    """Represents a collector job managed by the dispatcher."""
    name: str
    status: JobStatus = JobStatus.IDLE
    last_run: Optional[str] = None
    next_run: Optional[str] = None
    items_collected: int = 0
    error_count: int = 0
    last_error: Optional[str] = None
    run_count: int = 0
    duration_ms: Optional[float] = None
    metadata: Dict[str, Any] = field(default_factory=dict)


class DispatcherStub:
    """
    Stub dispatcher for dashboard integration.

    Provides the same interface the real dispatcher will expose,
    allowing the dashboard to operate before the dispatcher PR is merged.
    """

    KNOWN_COLLECTORS = ["rss", "github", "hn"]

    def __init__(self):
        self._jobs: Dict[str, CollectorJob] = {
            name: CollectorJob(name=name) for name in self.KNOWN_COLLECTORS
        }
        self._lock = threading.Lock()
        self._callbacks: List[Callable] = []

    def get_jobs(self) -> List[CollectorJob]:
        """Return all registered collector jobs."""
        with self._lock:
            return list(self._jobs.values())

    def get_job(self, name: str) -> Optional[CollectorJob]:
        """Return a specific collector job by name."""
        with self._lock:
            return self._jobs.get(name)

    def start_collector(self, name: str) -> bool:
        """Start a collector job."""
        with self._lock:
            job = self._jobs.get(name)
            if not job:
                return False
            if job.status == JobStatus.RUNNING:
                return False
            job.status = JobStatus.RUNNING
            job.last_run = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f") + "Z"
        self._notify_callbacks("start", name)
        return True

    def stop_collector(self, name: str) -> bool:
        """Stop a running collector job."""
        with self._lock:
            job = self._jobs.get(name)
            if not job:
                return False
            if job.status not in (JobStatus.RUNNING, JobStatus.QUEUED):
                return False
            job.status = JobStatus.IDLE
        self._notify_callbacks("stop", name)
        return True

    def pause_collector(self, name: str) -> bool:
        """Pause a running collector job."""
        with self._lock:
            job = self._jobs.get(name)
            if not job:
                return False
            if job.status != JobStatus.RUNNING:
                return False
            job.status = JobStatus.PAUSED
        self._notify_callbacks("pause", name)
        return True

    def resume_collector(self, name: str) -> bool:
        """Resume a paused collector job."""
        with self._lock:
            job = self._jobs.get(name)
            if not job:
                return False
            if job.status != JobStatus.PAUSED:
                return False
            job.status = JobStatus.RUNNING
        self._notify_callbacks("resume", name)
        return True

    def trigger_manual_run(self, name: str) -> bool:
        """Trigger an immediate manual run of a collector."""
        with self._lock:
            job = self._jobs.get(name)
            if not job:
                return False
            if job.status == JobStatus.RUNNING:
                job.status = JobStatus.QUEUED
            else:
                job.status = JobStatus.RUNNING
                job.last_run = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f") + "Z"
                job.run_count += 1
        self._notify_callbacks("manual_run", name)
        return True

    def update_job_result(
        self,
        name: str,
        success: bool,
        items_collected: int = 0,
        error: Optional[str] = None,
        duration_ms: Optional[float] = None,
    ) -> None:
        """Update a job with its run result (called after completion)."""
        with self._lock:
            job = self._jobs.get(name)
            if not job:
                return
            job.status = JobStatus.SUCCESS if success else JobStatus.FAILED
            job.items_collected += items_collected
            job.duration_ms = duration_ms
            if error:
                job.error_count += 1
                job.last_error = error
            job.last_run = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f") + "Z"

    def register_callback(self, callback: Callable) -> None:
        """Register a callback for job state changes."""
        self._callbacks.append(callback)

    def _notify_callbacks(self, event: str, job_name: str) -> None:
        for cb in self._callbacks:
            try:
                cb(event, job_name)
            except Exception:
                pass

    def get_summary(self) -> Dict[str, Any]:
        """Return summary statistics for all jobs."""
        with self._lock:
            jobs = list(self._jobs.values())
        return {
            "total": len(jobs),
            "running": sum(1 for j in jobs if j.status == JobStatus.RUNNING),
            "queued": sum(1 for j in jobs if j.status == JobStatus.QUEUED),
            "failed": sum(1 for j in jobs if j.status == JobStatus.FAILED),
            "paused": sum(1 for j in jobs if j.status == JobStatus.PAUSED),
            "idle": sum(1 for j in jobs if j.status == JobStatus.IDLE),
            "total_items": sum(j.items_collected for j in jobs),
            "total_errors": sum(j.error_count for j in jobs),
        }


# ---------------------------------------------------------------------------
# Dispatcher resolution: prefer real dispatcher, fall back to stub
# ---------------------------------------------------------------------------

def _try_load_real_dispatcher():
    """
    Attempt to import the real dispatcher from collectors/dispatcher.py.

    Returns the real dispatcher instance if available and compatible,
    otherwise returns None so the caller can fall back to DispatcherStub.
    """
    try:
        from collectors.dispatcher import get_dispatcher as _real_get  # type: ignore[import]
        instance = _real_get()
        if callable(getattr(instance, "get_jobs", None)):
            return instance
    except (ImportError, Exception):
        pass
    return None


_dispatcher_instance = None
_dispatcher_lock = threading.Lock()


def get_dispatcher():
    """
    Get the global dispatcher instance (singleton).

    Auto-detects the real dispatcher (collectors/dispatcher.py) and uses it
    when available; falls back to DispatcherStub transparently.
    """
    global _dispatcher_instance
    if _dispatcher_instance is None:
        with _dispatcher_lock:
            if _dispatcher_instance is None:
                real = _try_load_real_dispatcher()
                _dispatcher_instance = real if real is not None else DispatcherStub()
    return _dispatcher_instance


def reset_dispatcher() -> None:
    """Reset the singleton (test helper)."""
    global _dispatcher_instance
    with _dispatcher_lock:
        _dispatcher_instance = None

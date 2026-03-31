"""
Dashboard state management and data aggregation.

This module provides the DashboardState class which aggregates data from
the observability layer and dispatcher for display in the TUI.
Non-UI logic lives here so it can be tested independently.
"""

import json
import logging
import os
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Set

from observability.metrics import get_metrics_collector
from observability.health import get_health_checker, HealthStatus

from dashboard.dispatcher_stub import get_dispatcher, JobStatus
from collectors.dlq import get_dlq as _get_shared_dlq

_DEFAULT_STATE_FILE = Path(".dashboard_state.json")


class CollectorStatus(Enum):
    IDLE = "idle"
    RUNNING = "running"
    QUEUED = "queued"
    PAUSED = "paused"
    FAILED = "failed"
    SUCCESS = "success"


@dataclass
class CollectorJobState:
    """Snapshot of a collector job's current state."""
    name: str
    status: CollectorStatus
    last_run: Optional[str] = None
    items_collected: int = 0
    error_count: int = 0
    last_error: Optional[str] = None
    run_count: int = 0
    duration_ms: Optional[float] = None


@dataclass
class MetricSnapshot:
    """Snapshot of current metrics."""
    timestamp: str
    uptime_seconds: float
    total_items_collected: int
    total_errors: int
    active_collectors: int
    error_rate: float
    throughput_per_min: float
    collector_counters: Dict[str, int] = field(default_factory=dict)


@dataclass
class DLQSnapshot:
    """Snapshot of DLQ state."""
    size: int
    recent_failures: List[Dict[str, Any]] = field(default_factory=list)
    by_source: Dict[str, int] = field(default_factory=dict)
    by_error_type: Dict[str, int] = field(default_factory=dict)


@dataclass
class HealthSnapshot:
    """Snapshot of system health."""
    overall_status: str
    uptime_seconds: float
    checks: List[Dict[str, Any]] = field(default_factory=list)
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f") + "Z")


@dataclass
class LogEntry:
    """A single log entry for the log tail panel."""
    timestamp: str
    level: str
    message: str
    logger: str = ""


class DashboardState:
    """
    Central state manager for the TUI dashboard.

    Aggregates data from the observability layer (metrics, health checks)
    and the dispatcher. Designed to be polled from a background thread.

    Usage:
        state = DashboardState()
        state.start()

        # In render loop:
        snapshot = state.get_snapshot()

        state.stop()
    """

    LOG_BUFFER_SIZE = 100
    METRICS_HISTORY_SIZE = 60

    def __init__(
        self,
        refresh_interval: float = 2.0,
        dlq=None,
        state_file: Optional[Path] = None,
    ):
        self._refresh_interval = refresh_interval
        self._dlq = dlq if dlq is not None else _get_shared_dlq()
        self._state_file: Optional[Path] = (
            state_file if state_file is not None else _DEFAULT_STATE_FILE
        )

        # Single lock guards ALL mutable shared state
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

        self._collector_jobs: List[CollectorJobState] = []
        self._metrics: Optional[MetricSnapshot] = None
        self._dlq_state: Optional[DLQSnapshot] = None
        self._health: Optional[HealthSnapshot] = None
        self._log_tail: Deque[LogEntry] = deque(maxlen=self.LOG_BUFFER_SIZE)
        self._metrics_history: Deque[MetricSnapshot] = deque(maxlen=self.METRICS_HISTORY_SIZE)

        # Persistent paused/stopped collector names
        self._paused_collectors: Set[str] = set()
        self._stopped_collectors: Set[str] = set()

        self._prev_items_total = 0
        self._prev_items_time = time.time()

        self._dispatcher = get_dispatcher()
        self._metrics_collector = get_metrics_collector()
        self._health_checker = get_health_checker()

        self._load_persistent_state()
        self._log_handler = self._setup_log_handler()

    def _setup_log_handler(self) -> logging.Handler:
        """Install a log handler that feeds the log tail buffer."""
        handler = _DashboardLogHandler(self)
        handler.setLevel(logging.DEBUG)
        logging.getLogger().addHandler(handler)
        return handler

    def _teardown_log_handler(self) -> None:
        logging.getLogger().removeHandler(self._log_handler)

    # ------------------------------------------------------------------
    # Persistent state
    # ------------------------------------------------------------------

    def _load_persistent_state(self) -> None:
        """Load paused/stopped collector names from the JSON state file."""
        if self._state_file is None:
            return
        try:
            if self._state_file.exists():
                data = json.loads(self._state_file.read_text(encoding="utf-8"))
                self._paused_collectors = set(data.get("paused_collectors", []))
                self._stopped_collectors = set(data.get("stopped_collectors", []))
                self._restore_dispatcher_state()
        except Exception:
            pass

    def _save_persistent_state(self) -> None:
        """Persist paused/stopped collector names to the JSON state file."""
        if self._state_file is None:
            return
        try:
            with self._lock:
                data = {
                    "paused_collectors": sorted(self._paused_collectors),
                    "stopped_collectors": sorted(self._stopped_collectors),
                    "saved_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f") + "Z",
                }
            self._state_file.write_text(
                json.dumps(data, indent=2), encoding="utf-8"
            )
        except Exception:
            pass

    def _restore_dispatcher_state(self) -> None:
        """Re-apply persisted paused/stopped states to the dispatcher."""
        for name in list(self._paused_collectors):
            try:
                self._dispatcher.start_collector(name)
                self._dispatcher.pause_collector(name)
            except Exception:
                pass
        for name in list(self._stopped_collectors):
            try:
                self._dispatcher.stop_collector(name)
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Export
    # ------------------------------------------------------------------

    def export_state(self) -> Dict[str, Any]:
        """Return a JSON-serialisable snapshot of the full dashboard state."""
        with self._lock:
            jobs_raw = list(self._collector_jobs)
            metrics = self._metrics
            dlq_state = self._dlq_state
            health = self._health
            log_entries = list(self._log_tail)
            history = list(self._metrics_history)

        def _metric_dict(m: Optional[MetricSnapshot]) -> Optional[Dict[str, Any]]:
            if m is None:
                return None
            return {
                "timestamp": m.timestamp,
                "uptime_seconds": m.uptime_seconds,
                "total_items_collected": m.total_items_collected,
                "total_errors": m.total_errors,
                "active_collectors": m.active_collectors,
                "error_rate": m.error_rate,
                "throughput_per_min": m.throughput_per_min,
                "collector_counters": m.collector_counters,
            }

        return {
            "exported_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f") + "Z",
            "collector_jobs": [
                {
                    "name": j.name,
                    "status": j.status.value,
                    "last_run": j.last_run,
                    "items_collected": j.items_collected,
                    "error_count": j.error_count,
                    "last_error": j.last_error,
                    "run_count": j.run_count,
                    "duration_ms": j.duration_ms,
                }
                for j in jobs_raw
            ],
            "metrics": _metric_dict(metrics),
            "dlq": {
                "size": dlq_state.size if dlq_state else 0,
                "by_source": dlq_state.by_source if dlq_state else {},
                "by_error_type": dlq_state.by_error_type if dlq_state else {},
            },
            "health": {
                "overall_status": health.overall_status if health else "unknown",
                "uptime_seconds": health.uptime_seconds if health else 0,
                "checks": health.checks if health else [],
            },
            "log_tail": [
                {
                    "timestamp": e.timestamp,
                    "level": e.level,
                    "message": e.message,
                    "logger": e.logger,
                }
                for e in log_entries[-20:]
            ],
            "metrics_history": [_metric_dict(m) for m in history],
            "persistent_state": {
                "paused_collectors": sorted(self._paused_collectors),
                "stopped_collectors": sorted(self._stopped_collectors),
            },
        }

    def start(self) -> None:
        """Start background polling thread."""
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._poll_loop,
            name="dashboard-state-poll",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        """Stop background polling thread and persist state."""
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5.0)
        self._save_persistent_state()
        self._teardown_log_handler()

    def _poll_loop(self) -> None:
        """Background polling loop."""
        while not self._stop_event.is_set():
            try:
                self._refresh()
            except Exception:
                pass
            self._stop_event.wait(self._refresh_interval)

    def _refresh(self) -> None:
        """Refresh all state from data sources."""
        jobs = self._collect_jobs()
        metrics = self._collect_metrics()
        dlq_state = self._collect_dlq()
        health = self._collect_health()

        with self._lock:
            self._collector_jobs = jobs
            self._metrics = metrics
            self._dlq_state = dlq_state
            self._health = health
            if metrics:
                self._metrics_history.append(metrics)

    def _collect_jobs(self) -> List[CollectorJobState]:
        """Collect job states from dispatcher."""
        jobs = []
        enum_status_map = {
            JobStatus.IDLE: CollectorStatus.IDLE,
            JobStatus.RUNNING: CollectorStatus.RUNNING,
            JobStatus.QUEUED: CollectorStatus.QUEUED,
            JobStatus.PAUSED: CollectorStatus.PAUSED,
            JobStatus.FAILED: CollectorStatus.FAILED,
            JobStatus.SUCCESS: CollectorStatus.SUCCESS,
        }
        str_status_map = {
            "idle": CollectorStatus.IDLE,
            "running": CollectorStatus.RUNNING,
            "queued": CollectorStatus.QUEUED,
            "paused": CollectorStatus.PAUSED,
            "failed": CollectorStatus.FAILED,
            "success": CollectorStatus.SUCCESS,
        }
        for job in self._dispatcher.get_jobs():
            if isinstance(job, dict):
                raw_status = job.get("status", "idle")
                collector_status = str_status_map.get(raw_status, CollectorStatus.IDLE)
                jobs.append(CollectorJobState(
                    name=job["name"],
                    status=collector_status,
                    last_run=job.get("last_run"),
                    items_collected=job.get("items_collected", 0),
                    error_count=job.get("error_count", 0),
                    last_error=job.get("last_error"),
                    run_count=job.get("run_count", 0),
                    duration_ms=job.get("duration_ms"),
                ))
            else:
                raw_status = job.status
                collector_status = enum_status_map.get(raw_status, CollectorStatus.IDLE)
                jobs.append(CollectorJobState(
                    name=job.name,
                    status=collector_status,
                    last_run=job.last_run,
                    items_collected=job.items_collected,
                    error_count=job.error_count,
                    last_error=job.last_error,
                    run_count=job.run_count,
                    duration_ms=job.duration_ms,
                ))
        return jobs

    def _collect_metrics(self) -> MetricSnapshot:
        """Collect current metrics snapshot."""
        raw = self._metrics_collector.get_all_metrics()
        now = time.time()

        uptime = raw["metadata"]["uptime_seconds"]
        counters = raw.get("counters", {})
        gauges = raw.get("gauges", {})

        total_items = sum(
            v["value"] for k, v in counters.items()
            if "items" in k or "collected" in k
        )
        total_errors = sum(
            v["value"] for k, v in counters.items()
            if "error" in k or "fail" in k
        )

        active_gauge = gauges.get("active_collectors", {})
        active_collectors = int(active_gauge.get("value", 0)) if active_gauge else 0

        run_total = sum(
            v["value"] for k, v in counters.items()
            if "run" in k or "total" in k
        )

        error_rate = (total_errors / run_total * 100) if run_total > 0 else 0.0

        elapsed = now - self._prev_items_time
        delta_items = max(0, total_items - self._prev_items_total)
        throughput = (delta_items / elapsed * 60) if elapsed > 0 else 0.0
        self._prev_items_total = total_items
        self._prev_items_time = now

        collector_counters: Dict[str, int] = {}
        for k, v in counters.items():
            if "collector" in k.lower():
                collector_counters[k] = v["value"]

        return MetricSnapshot(
            timestamp=raw["metadata"]["timestamp"],
            uptime_seconds=uptime,
            total_items_collected=total_items,
            total_errors=total_errors,
            active_collectors=active_collectors,
            error_rate=error_rate,
            throughput_per_min=throughput,
            collector_counters=collector_counters,
        )

    def _collect_dlq(self) -> DLQSnapshot:
        """Collect DLQ state."""
        if self._dlq is None:
            return DLQSnapshot(size=0)

        try:
            size = self._dlq.size()
            items = self._dlq.list_items(limit=10)
            recent_failures = []
            by_source: Dict[str, int] = {}
            by_error_type: Dict[str, int] = {}

            for item in items:
                recent_failures.append({
                    "id": item.id,
                    "source": item.source or "unknown",
                    "error_type": item.error_type,
                    "reason": item.reason[:80],
                    "timestamp": item.timestamp,
                    "retry_count": item.retry_count,
                })
                src = item.source or "unknown"
                by_source[src] = by_source.get(src, 0) + 1
                et = item.error_type
                by_error_type[et] = by_error_type.get(et, 0) + 1

            self._metrics_collector.gauge("dlq.size").set(float(size))

            return DLQSnapshot(
                size=size,
                recent_failures=recent_failures,
                by_source=by_source,
                by_error_type=by_error_type,
            )
        except Exception:
            return DLQSnapshot(size=0)

    def _collect_health(self) -> HealthSnapshot:
        """Collect health check results."""
        try:
            result = self._health_checker.check_health()
            checks = []
            for check in result.checks:
                checks.append({
                    "name": check.name,
                    "status": check.status.value,
                    "message": check.message,
                    "duration_ms": check.duration_ms,
                    "details": check.details,
                })
            return HealthSnapshot(
                overall_status=result.status.value,
                uptime_seconds=result.uptime_seconds,
                checks=checks,
                timestamp=result.timestamp,
            )
        except Exception:
            return HealthSnapshot(
                overall_status="unknown",
                uptime_seconds=0,
            )

    def add_log_entry(self, entry: LogEntry) -> None:
        """Add a log entry to the tail buffer (thread-safe)."""
        with self._lock:
            self._log_tail.append(entry)

    def get_collector_jobs(self) -> List[CollectorJobState]:
        with self._lock:
            return list(self._collector_jobs)

    def get_metrics(self) -> Optional[MetricSnapshot]:
        with self._lock:
            return self._metrics

    def get_dlq_state(self) -> Optional[DLQSnapshot]:
        with self._lock:
            return self._dlq_state

    def get_health(self) -> Optional[HealthSnapshot]:
        with self._lock:
            return self._health

    def get_log_tail(self, n: int = 20) -> List[LogEntry]:
        with self._lock:
            entries = list(self._log_tail)
        return entries[-n:]

    def get_metrics_history(self) -> List[MetricSnapshot]:
        with self._lock:
            return list(self._metrics_history)

    def start_collector(self, name: str) -> bool:
        self._dispatcher.start_collector(name)
        with self._lock:
            self._stopped_collectors.discard(name)
            self._paused_collectors.discard(name)
        self._save_persistent_state()
        return True

    def stop_collector(self, name: str) -> bool:
        self._dispatcher.stop_collector(name)
        with self._lock:
            self._stopped_collectors.add(name)
            self._paused_collectors.discard(name)
        self._save_persistent_state()
        return True

    def pause_collector(self, name: str) -> bool:
        self._dispatcher.pause_collector(name)
        with self._lock:
            self._paused_collectors.add(name)
            self._stopped_collectors.discard(name)
        self._save_persistent_state()
        return True

    def resume_collector(self, name: str) -> bool:
        self._dispatcher.resume_collector(name)
        with self._lock:
            self._paused_collectors.discard(name)
            self._stopped_collectors.discard(name)
        self._save_persistent_state()
        return True

    def trigger_manual_run(self, name: str) -> bool:
        return self._dispatcher.trigger_manual_run(name)

    def retry_dlq_item(self, item_id: str) -> Optional[Dict[str, Any]]:
        if self._dlq is None:
            return None
        return self._dlq.retry(item_id)

    def clear_dlq(self, older_than_days: Optional[int] = None) -> int:
        if self._dlq is None:
            return 0
        return self._dlq.clear(older_than_days=older_than_days)

    def get_dispatcher_summary(self) -> Dict[str, Any]:
        return self._dispatcher.get_summary()

    def get_paused_collectors(self) -> List[str]:
        """Return names of collectors that are persistently paused."""
        with self._lock:
            return sorted(self._paused_collectors)

    def get_stopped_collectors(self) -> List[str]:
        """Return names of collectors that are persistently stopped."""
        with self._lock:
            return sorted(self._stopped_collectors)

    def force_refresh(self) -> None:
        """Force an immediate state refresh."""
        self._refresh()


class _DashboardLogHandler(logging.Handler):
    """Log handler that captures entries into the dashboard state buffer."""

    def __init__(self, state: DashboardState):
        super().__init__()
        self._state = state

    def emit(self, record: logging.LogRecord) -> None:
        try:
            entry = LogEntry(
                timestamp=datetime.now(timezone.utc).strftime("%H:%M:%S"),
                level=record.levelname,
                message=self.format(record)[:200],
                logger=record.name,
            )
            self._state.add_log_entry(entry)
        except Exception:
            pass

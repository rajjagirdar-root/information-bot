"""
Bot Scheduler

Uses APScheduler to run each enabled collector on its configured cron schedule.

Features:
- Loads configuration from config.yaml
- Registers enabled collectors as cron jobs
- Misfire grace period: skips misfired executions and logs a warning
- Per-collector concurrency limits (max_concurrent_runs)
- Per-collector jitter (jitter_seconds) to avoid thundering herd
- Config hot-reloading via watchdog (reloads without restart)
- Supports one-off manual triggers via run_collector()
- Integrates with observability (structured logging, metrics, health checks)
- Routes failed collector runs to the DLQ with full traceback
- Prometheus metrics for scheduler lag (time between scheduled and actual run)
"""

import importlib
import logging
import random
import time
import traceback
from datetime import datetime
from typing import Dict, List, Optional

from apscheduler.executors.pool import ThreadPoolExecutor
from apscheduler.jobstores.memory import MemoryJobStore
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.events import (
    EVENT_JOB_ERROR,
    EVENT_JOB_EXECUTED,
    EVENT_JOB_MISSED,
    JobExecutionEvent,
)

from config.config import BotConfig, CollectorConfig, load_config
from observability import get_logger, get_metrics_collector, get_health_checker
from observability.health import HealthCheckResult, HealthStatus
from collectors.dlq import InMemoryDLQ

logger = get_logger(__name__, component="scheduler")


def _build_job_id(collector_name: str) -> str:
    return f"collector_{collector_name}"


def _run_collector_job(
    collector_name: str,
    timeout: int,
    jitter_seconds: int = 0,
    scheduled_time: Optional[float] = None,
) -> None:
    """
    Wrapper executed by APScheduler for each scheduled collector run.

    Dynamically imports the collector module, instantiates and runs it,
    records metrics, and sends failures to the DLQ with full traceback.

    Args:
        collector_name: Name of the collector to run.
        timeout: Maximum run time in seconds.
        jitter_seconds: Maximum random delay (seconds) before starting.
        scheduled_time: Unix timestamp when the job was scheduled to fire
                        (used to compute scheduler lag metric).
    """
    metrics = get_metrics_collector()
    dlq = _get_dlq()

    # --- jitter ---
    if jitter_seconds > 0:
        delay = random.uniform(0, jitter_seconds)
        logger.debug(
            "Applying jitter delay",
            extra={"collector": collector_name, "delay_seconds": round(delay, 2)},
        )
        time.sleep(delay)

    start = time.time()

    # --- scheduler lag metric ---
    if scheduled_time is not None:
        lag_seconds = start - scheduled_time
        metrics.histogram(
            "scheduler.lag_seconds", labels={"collector": collector_name}
        ).observe(lag_seconds)
        logger.debug(
            "Scheduler lag",
            extra={"collector": collector_name, "lag_seconds": round(lag_seconds, 3)},
        )

    logger.info("Starting scheduled run", extra={"collector": collector_name})
    metrics.counter("collector.runs.started", labels={"collector": collector_name}).inc()

    try:
        module = importlib.import_module(f"collectors.{collector_name.lower()}")
        # Convention: class name matches module name, e.g. collectors.hn -> HackerNewsCollector
        # Try a few naming conventions
        cls = _find_collector_class(module, collector_name)
        if cls is None:
            raise ImportError(
                f"Could not find a BaseCollector subclass in collectors.{collector_name}"
            )

        collector = cls()
        result = collector.run()
        duration_ms = (time.time() - start) * 1000

        if result.status == "success":
            logger.info(
                "Collector run succeeded",
                extra={
                    "collector": collector_name,
                    "item_count": result.count,
                    "duration_ms": round(duration_ms, 2),
                },
            )
            metrics.counter(
                "collector.runs.success", labels={"collector": collector_name}
            ).inc()
            metrics.histogram("collector.duration_ms", labels={"collector": collector_name}).observe(duration_ms)
        else:
            error_msg = result.error or "Unknown error"
            logger.warning(
                "Collector run returned non-success status",
                extra={
                    "collector": collector_name,
                    "status": result.status,
                    "error": error_msg,
                    "duration_ms": round(duration_ms, 2),
                },
            )
            metrics.counter(
                "collector.runs.failed", labels={"collector": collector_name}
            ).inc()
            dlq.send(
                {"collector": collector_name, "status": result.status},
                reason=error_msg,
                error_type="CollectorError",
                source=collector_name,
            )

    except Exception as exc:
        duration_ms = (time.time() - start) * 1000
        tb = traceback.format_exc()
        logger.error(
            "Collector run raised an exception",
            extra={
                "collector": collector_name,
                "error": str(exc),
                "duration_ms": round(duration_ms, 2),
            },
            exc_info=True,
        )
        metrics.counter(
            "collector.runs.failed", labels={"collector": collector_name}
        ).inc()
        dlq.send(
            {"collector": collector_name},
            reason=str(exc),
            error_type=type(exc).__name__,
            source=collector_name,
            metadata={"traceback": tb},
        )
        raise


def _find_collector_class(module, collector_name: str):
    """
    Find a BaseCollector subclass in the given module.

    Tries:
    1. A class whose name matches collector_name (case-insensitive)
    2. Any class that is a subclass of BaseCollector
    """
    import inspect
    try:
        from collectors.base import BaseCollector
    except ImportError:
        BaseCollector = None

    candidates = []
    for attr_name in dir(module):
        obj = getattr(module, attr_name)
        if not inspect.isclass(obj):
            continue
        if BaseCollector is not None and issubclass(obj, BaseCollector) and obj is not BaseCollector:
            candidates.append((attr_name, obj))

    if not candidates:
        return None

    # Prefer exact name match (case-insensitive)
    lower = collector_name.lower()
    for name, cls in candidates:
        if name.lower() == lower or name.lower() == lower + "collector":
            return cls

    # Fall back to first candidate
    return candidates[0][1]


# Module-level DLQ singleton (replaceable for testing)
_dlq_instance: Optional[InMemoryDLQ] = None


def _get_dlq() -> InMemoryDLQ:
    global _dlq_instance
    if _dlq_instance is None:
        _dlq_instance = InMemoryDLQ()
    return _dlq_instance


def set_dlq(dlq) -> None:
    """Replace the DLQ instance (useful for testing)."""
    global _dlq_instance
    _dlq_instance = dlq


def _scheduled_collector_wrapper(collector_name: str, timeout: int, jitter_seconds: int) -> None:
    """
    APScheduler job function that captures the actual fire time for lag tracking,
    then delegates to _run_collector_job.
    """
    scheduled_time = time.time()
    _run_collector_job(
        collector_name,
        timeout,
        jitter_seconds=jitter_seconds,
        scheduled_time=scheduled_time,
    )


class BotScheduler:
    """
    Manages the APScheduler-based collection scheduler.

    Usage:
        scheduler = BotScheduler()           # loads config.yaml automatically
        scheduler = BotScheduler("my.yaml")  # explicit config path
        scheduler.start()
        scheduler.run_collector("hn")        # one-off trigger
        info = scheduler.get_status()
        scheduler.stop()

    Hot-reload:
        When watch=True (default when config_path is provided and watchdog is available),
        the scheduler watches config.yaml for changes and automatically re-registers
        collectors without restarting the process.
    """

    def __init__(
        self,
        config_path: Optional[str] = None,
        config: Optional[BotConfig] = None,
        watch: bool = True,
    ):
        """
        Args:
            config_path: Path to config.yaml. Uses default search if None.
            config: Pre-built BotConfig. Takes precedence over config_path.
            watch: If True and watchdog is available, watch config_path for changes.
        """
        self._config_path = config_path
        self._watch = watch
        self._file_observer = None

        if config is not None:
            self._config = config
        else:
            self._config = load_config(config_path)

        jobstores = {"default": MemoryJobStore()}
        executors = {"default": ThreadPoolExecutor(max_workers=4)}
        job_defaults = {
            "coalesce": True,       # only run once if multiple misfires
            "misfire_grace_time": 60,  # skip and log if > 60 s late
        }

        self._scheduler = BackgroundScheduler(
            jobstores=jobstores,
            executors=executors,
            job_defaults=job_defaults,
        )
        self._scheduler.add_listener(self._on_job_event, EVENT_JOB_EXECUTED | EVENT_JOB_ERROR | EVENT_JOB_MISSED)
        self._registered_collectors: Dict[str, CollectorConfig] = {}

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def start(self) -> None:
        """Register all enabled collectors and start the scheduler."""
        self._register_collectors()
        self._scheduler.start()
        self._register_health_check()
        if self._watch and self._config_path is not None:
            self._start_config_watcher()
        logger.info(
            "Scheduler started",
            extra={"registered": list(self._registered_collectors.keys())},
        )

    def stop(self) -> None:
        """Stop the scheduler (waits for running jobs to finish)."""
        self._stop_config_watcher()
        if self._scheduler.running:
            self._scheduler.shutdown(wait=True)
            logger.info("Scheduler stopped")

    @property
    def running(self) -> bool:
        return self._scheduler.running

    # ------------------------------------------------------------------
    # Registration
    # ------------------------------------------------------------------

    def _register_collectors(self) -> None:
        enabled = self._config.get_enabled_collectors()
        for name, cfg in enabled.items():
            self._add_collector_job(name, cfg)

    # ------------------------------------------------------------------
    # Config hot-reload
    # ------------------------------------------------------------------

    def reload_config(self) -> None:
        """
        Reload configuration from disk and re-register collectors.

        All existing scheduled jobs are removed and re-added from the new config.
        The scheduler process keeps running — no restart needed.
        """
        if self._config_path is None:
            logger.warning("Cannot reload config: no config_path set")
            return

        try:
            new_config = load_config(self._config_path)
        except Exception as exc:
            logger.error(
                "Failed to reload config; keeping existing config",
                extra={"error": str(exc)},
                exc_info=True,
            )
            return

        logger.info("Reloading scheduler configuration", extra={"config_path": self._config_path})

        for job_id in [_build_job_id(n) for n in list(self._registered_collectors.keys())]:
            try:
                self._scheduler.remove_job(job_id)
            except Exception:
                pass
        self._registered_collectors.clear()

        self._config = new_config
        self._register_collectors()
        logger.info(
            "Scheduler configuration reloaded",
            extra={"registered": list(self._registered_collectors.keys())},
        )

    def _start_config_watcher(self) -> None:
        """Start a watchdog observer to watch config_path for changes."""
        try:
            from watchdog.observers import Observer
            from watchdog.events import FileSystemEventHandler
        except ImportError:
            logger.debug(
                "watchdog not installed; config hot-reload disabled. "
                "Install watchdog to enable: pip install watchdog"
            )
            return

        import os
        config_path = os.path.abspath(self._config_path)
        config_dir = os.path.dirname(config_path)
        config_file = os.path.basename(config_path)
        scheduler_ref = self

        class _ConfigChangeHandler(FileSystemEventHandler):
            def on_modified(self, event):
                if not event.is_directory and os.path.basename(event.src_path) == config_file:
                    logger.info(
                        "Config file changed, reloading",
                        extra={"path": event.src_path},
                    )
                    scheduler_ref.reload_config()

            def on_created(self, event):
                if not event.is_directory and os.path.basename(event.src_path) == config_file:
                    logger.info(
                        "Config file created, reloading",
                        extra={"path": event.src_path},
                    )
                    scheduler_ref.reload_config()

        self._file_observer = Observer()
        self._file_observer.schedule(_ConfigChangeHandler(), path=config_dir, recursive=False)
        self._file_observer.start()
        logger.info("Config hot-reload watcher started", extra={"watching": config_path})

    def _stop_config_watcher(self) -> None:
        """Stop the watchdog observer if running."""
        if self._file_observer is not None:
            try:
                self._file_observer.stop()
                self._file_observer.join(timeout=5)
            except Exception:
                pass
            self._file_observer = None

    def _add_collector_job(self, name: str, cfg: CollectorConfig) -> None:
        parts = cfg.schedule.strip().split()
        if len(parts) != 5:
            logger.error(
                "Invalid cron expression; skipping collector",
                extra={"collector": name, "schedule": cfg.schedule},
            )
            return

        minute, hour, day, month, day_of_week = parts
        trigger = CronTrigger(
            minute=minute,
            hour=hour,
            day=day,
            month=month,
            day_of_week=day_of_week,
        )

        self._scheduler.add_job(
            func=_scheduled_collector_wrapper,
            trigger=trigger,
            id=_build_job_id(name),
            name=f"collect:{name}",
            args=[name, cfg.timeout, cfg.jitter_seconds],
            kwargs={},
            max_instances=cfg.max_concurrent_runs,
            replace_existing=True,
        )
        self._registered_collectors[name] = cfg
        logger.info(
            "Registered collector job",
            extra={
                "collector": name,
                "schedule": cfg.schedule,
                "timeout": cfg.timeout,
                "max_concurrent_runs": cfg.max_concurrent_runs,
                "jitter_seconds": cfg.jitter_seconds,
            },
        )

    # ------------------------------------------------------------------
    # Manual trigger
    # ------------------------------------------------------------------

    def run_collector(self, collector_name: str) -> None:
        """
        Trigger an immediate one-off run of a collector.

        The collector does not need to be scheduled — this will import and
        run it directly, bypassing the scheduler.

        Args:
            collector_name: Name key from config collectors section.

        Raises:
            ValueError: If the collector is not found in config.
        """
        cfg = self._config.collectors.get(collector_name)
        if cfg is None:
            raise ValueError(
                f"Collector '{collector_name}' not found in configuration. "
                f"Available: {list(self._config.collectors.keys())}"
            )

        logger.info("Manual trigger", extra={"collector": collector_name})
        _run_collector_job(collector_name, cfg.timeout, jitter_seconds=0)

    # ------------------------------------------------------------------
    # Status
    # ------------------------------------------------------------------

    def get_status(self) -> Dict:
        """
        Return current scheduler status and per-collector next-run information.

        Returns:
            dict with keys:
              - running: bool
              - jobs: list of dicts with name, next_run_time, schedule
        """
        jobs = []
        for job in self._scheduler.get_jobs():
            next_run = job.next_run_time
            jobs.append(
                {
                    "id": job.id,
                    "name": job.name,
                    "next_run_time": next_run.isoformat() if next_run else None,
                }
            )

        return {
            "running": self._scheduler.running,
            "jobs": jobs,
        }

    def get_job_names(self) -> List[str]:
        """Return list of registered collector names."""
        return list(self._registered_collectors.keys())

    # ------------------------------------------------------------------
    # Event listener
    # ------------------------------------------------------------------

    def _on_job_event(self, event: JobExecutionEvent) -> None:
        metrics = get_metrics_collector()

        if event.code == EVENT_JOB_MISSED:
            logger.warning(
                "Job missed (skipping)",
                extra={"job_id": event.job_id, "scheduled_run_time": str(event.scheduled_run_time)},
            )
            metrics.counter("scheduler.jobs.missed", labels={"job_id": event.job_id}).inc()

        elif event.code == EVENT_JOB_ERROR:
            logger.error(
                "Job raised unhandled exception",
                extra={"job_id": event.job_id, "error": str(event.exception)},
            )
            metrics.counter("scheduler.jobs.error", labels={"job_id": event.job_id}).inc()

        elif event.code == EVENT_JOB_EXECUTED:
            logger.debug(
                "Job executed successfully",
                extra={"job_id": event.job_id},
            )
            metrics.counter("scheduler.jobs.executed", labels={"job_id": event.job_id}).inc()

    # ------------------------------------------------------------------
    # Health check integration
    # ------------------------------------------------------------------

    def _register_health_check(self) -> None:
        health = get_health_checker()

        def check_scheduler() -> HealthCheckResult:
            if self._scheduler.running:
                return HealthCheckResult(
                    name="scheduler",
                    status=HealthStatus.HEALTHY,
                    message=f"Scheduler running with {len(self._scheduler.get_jobs())} job(s)",
                    details={"job_count": len(self._scheduler.get_jobs())},
                )
            return HealthCheckResult(
                name="scheduler",
                status=HealthStatus.UNHEALTHY,
                message="Scheduler is not running",
            )

        health.register_check("scheduler", check_scheduler)

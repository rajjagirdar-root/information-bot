"""
Bot Scheduler

Uses APScheduler to run each enabled collector on its configured cron schedule.

Features:
- Loads configuration from config.yaml
- Registers enabled collectors as cron jobs
- Misfire grace period: skips misfired executions and logs a warning
- Supports one-off manual triggers via run_collector()
- Integrates with observability (structured logging, metrics, health checks)
- Routes failed collector runs to the DLQ
"""

import importlib
import logging
import time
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
from collectors.dlq import get_dlq as _get_shared_dlq

logger = get_logger(__name__, component="scheduler")

# Allowlist of permitted collector module names.  Any collector_name that is
# not in this set will be rejected before a dynamic import is attempted,
# preventing arbitrary module injection via config or the manual-trigger API.
_ALLOWED_COLLECTOR_MODULES: frozenset = frozenset({"hn", "rss", "github"})


def _build_job_id(collector_name: str) -> str:
    return f"collector_{collector_name}"


def _run_collector_job(collector_name: str, timeout: int, db=None) -> None:
    """
    Wrapper executed by APScheduler for each scheduled collector run.

    Dynamically imports the collector module, instantiates and runs it,
    records metrics, persists results to the database, and sends failures to the DLQ.
    """
    metrics = get_metrics_collector()
    dlq = _get_dlq()
    start = time.time()

    logger.info("Starting scheduled run", extra={"collector": collector_name})
    metrics.counter("collector.runs.started", labels={"collector": collector_name}).inc()

    run_id = None
    if db is not None:
        try:
            run_id = db.create_run(collector_name)
        except Exception as exc:
            logger.warning(
                "Failed to create run record in database",
                extra={"collector": collector_name, "error": str(exc)},
            )

    try:
        normalized = collector_name.lower()
        if normalized not in _ALLOWED_COLLECTOR_MODULES:
            raise ValueError(
                f"Collector '{collector_name}' is not in the allowed collector modules list: "
                f"{sorted(_ALLOWED_COLLECTOR_MODULES)}"
            )
        module = importlib.import_module(f"collectors.{normalized}")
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

            if db is not None and run_id is not None:
                try:
                    if result.data:
                        db.insert_results(run_id, result.data)
                    db.update_run_status(run_id, "success")
                except Exception as exc:
                    logger.warning(
                        "Failed to persist collector results to database",
                        extra={"collector": collector_name, "error": str(exc)},
                    )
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

            if db is not None and run_id is not None:
                try:
                    db.insert_error(run_id, "CollectorError", error_msg)
                    db.update_run_status(run_id, "failure")
                except Exception as exc:
                    logger.warning(
                        "Failed to persist collector error to database",
                        extra={"collector": collector_name, "error": str(exc)},
                    )

            dlq.send(
                {"collector": collector_name, "status": result.status},
                reason=error_msg,
                error_type="CollectorError",
                source=collector_name,
            )

    except Exception as exc:
        duration_ms = (time.time() - start) * 1000
        logger.error(
            "Collector run raised an exception",
            extra={
                "collector": collector_name,
                "error": str(exc),
                "duration_ms": round(duration_ms, 2),
            },
        )
        metrics.counter(
            "collector.runs.failed", labels={"collector": collector_name}
        ).inc()

        if db is not None and run_id is not None:
            try:
                db.insert_error(run_id, type(exc).__name__, str(exc))
                db.update_run_status(run_id, "failure")
            except Exception as db_exc:
                logger.warning(
                    "Failed to persist exception to database",
                    extra={"collector": collector_name, "error": str(db_exc)},
                )

        dlq.send(
            {"collector": collector_name},
            reason=str(exc),
            error_type=type(exc).__name__,
            source=collector_name,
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


def _get_dlq():
    """Return the shared DLQ singleton from collectors.dlq."""
    return _get_shared_dlq()


def set_dlq(dlq) -> None:
    """Replace the shared DLQ singleton (useful for testing)."""
    from collectors.dlq import set_dlq as _set_shared_dlq
    _set_shared_dlq(dlq)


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
    """

    def __init__(self, config_path: Optional[str] = None, config: Optional[BotConfig] = None, db=None):
        """
        Args:
            config_path: Path to config.yaml. Uses default search if None.
            config: Pre-built BotConfig. Takes precedence over config_path.
            db: Database instance for persisting collector results. If None,
                results are logged but not stored.
        """
        if config is not None:
            self._config = config
        else:
            self._config = load_config(config_path)

        self._db = db

        jobstores = {"default": MemoryJobStore()}
        executors = {"default": ThreadPoolExecutor(max_workers=4)}
        job_defaults = {
            "coalesce": True,       # only run once if multiple misfires
            "max_instances": 1,     # prevent overlapping runs of the same job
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
        logger.info(
            "Scheduler started",
            extra={"registered": list(self._registered_collectors.keys())},
        )

    def stop(self) -> None:
        """Stop the scheduler (waits for running jobs to finish)."""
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
            func=_run_collector_job,
            trigger=trigger,
            id=_build_job_id(name),
            name=f"collect:{name}",
            args=[name, cfg.timeout, self._db],
            replace_existing=True,
        )
        self._registered_collectors[name] = cfg
        logger.info(
            "Registered collector job",
            extra={"collector": name, "schedule": cfg.schedule, "timeout": cfg.timeout},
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
        if collector_name.lower() not in _ALLOWED_COLLECTOR_MODULES:
            raise ValueError(
                f"Collector '{collector_name}' is not in the allowed collector modules list: "
                f"{sorted(_ALLOWED_COLLECTOR_MODULES)}"
            )
        cfg = self._config.collectors.get(collector_name)
        if cfg is None:
            raise ValueError(
                f"Collector '{collector_name}' not found in configuration. "
                f"Available: {list(self._config.collectors.keys())}"
            )

        logger.info("Manual trigger", extra={"collector": collector_name})
        _run_collector_job(collector_name, cfg.timeout, self._db)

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

"""
Tests for bot/scheduler.py

Covers:
- BotScheduler initialization and lifecycle (start/stop)
- Collector registration from config
- get_status() returns expected structure
- run_collector() one-off trigger
- Misfire handling (mocked APScheduler events)
- Unknown collector raises ValueError
- DLQ integration on failure
- Health check registration
"""

import time
from unittest.mock import MagicMock, patch, call

import pytest

from config.config import BotConfig, CollectorConfig, LoggingConfig
from bot.scheduler import BotScheduler, _run_collector_job, set_dlq, _get_dlq
from collectors.dlq import InMemoryDLQ
from apscheduler.events import EVENT_JOB_MISSED, EVENT_JOB_ERROR, EVENT_JOB_EXECUTED


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_config(collectors=None, db_path="data/test.db"):
    """Build a BotConfig with optional collectors dict."""
    if collectors is None:
        collectors = {
            "hn": CollectorConfig(
                name="hn",
                enabled=True,
                schedule="0 * * * *",
                timeout=10,
            ),
            "github": CollectorConfig(
                name="github",
                enabled=False,
                schedule="0 */6 * * *",
                timeout=30,
            ),
        }
    return BotConfig(
        database_path=db_path,
        logging=LoggingConfig(),
        collectors=collectors,
    )


# ---------------------------------------------------------------------------
# Scheduler lifecycle
# ---------------------------------------------------------------------------

class TestBotSchedulerLifecycle:
    def test_init_with_config(self):
        config = _make_config()
        scheduler = BotScheduler(config=config)
        assert not scheduler.running

    def test_start_and_stop(self):
        config = _make_config()
        scheduler = BotScheduler(config=config)
        scheduler.start()
        assert scheduler.running
        scheduler.stop()
        assert not scheduler.running

    def test_stop_when_not_running(self):
        config = _make_config()
        scheduler = BotScheduler(config=config)
        scheduler.stop()  # should not raise

    def test_start_registers_only_enabled(self):
        config = _make_config()
        scheduler = BotScheduler(config=config)
        scheduler.start()
        try:
            names = scheduler.get_job_names()
            assert "hn" in names
            assert "github" not in names
        finally:
            scheduler.stop()

    def test_no_collectors_starts_ok(self):
        config = _make_config(collectors={})
        scheduler = BotScheduler(config=config)
        scheduler.start()
        assert scheduler.running
        scheduler.stop()


# ---------------------------------------------------------------------------
# get_status()
# ---------------------------------------------------------------------------

class TestGetStatus:
    def test_status_not_running(self):
        config = _make_config()
        scheduler = BotScheduler(config=config)
        status = scheduler.get_status()
        assert status["running"] is False

    def test_status_running_has_jobs(self):
        config = _make_config()
        scheduler = BotScheduler(config=config)
        scheduler.start()
        try:
            status = scheduler.get_status()
            assert status["running"] is True
            job_names = [j["name"] for j in status["jobs"]]
            assert any("hn" in n for n in job_names)
        finally:
            scheduler.stop()

    def test_status_job_fields(self):
        config = _make_config()
        scheduler = BotScheduler(config=config)
        scheduler.start()
        try:
            status = scheduler.get_status()
            for job in status["jobs"]:
                assert "id" in job
                assert "name" in job
                assert "next_run_time" in job
        finally:
            scheduler.stop()

    def test_status_disabled_collector_not_in_jobs(self):
        config = _make_config()
        scheduler = BotScheduler(config=config)
        scheduler.start()
        try:
            status = scheduler.get_status()
            job_names = [j["name"] for j in status["jobs"]]
            assert not any("github" in n for n in job_names)
        finally:
            scheduler.stop()


# ---------------------------------------------------------------------------
# run_collector() - one-off manual trigger
# ---------------------------------------------------------------------------

class TestRunCollector:
    def test_run_unknown_collector_raises(self):
        config = _make_config()
        scheduler = BotScheduler(config=config)
        with pytest.raises(ValueError, match="not found in configuration"):
            scheduler.run_collector("nonexistent_collector")

    def test_run_collector_calls_job_function(self):
        config = _make_config()
        scheduler = BotScheduler(config=config)

        with patch("bot.scheduler._run_collector_job") as mock_run:
            scheduler.run_collector("hn")
            mock_run.assert_called_once_with("hn", 10, jitter_seconds=0)

    def test_run_disabled_collector_still_works(self):
        """Disabled collectors are still in config and can be triggered manually."""
        config = _make_config()
        scheduler = BotScheduler(config=config)

        with patch("bot.scheduler._run_collector_job") as mock_run:
            scheduler.run_collector("github")
            mock_run.assert_called_once_with("github", 30, jitter_seconds=0)

    def test_run_collector_error_propagates(self):
        config = _make_config()
        scheduler = BotScheduler(config=config)

        with patch("bot.scheduler._run_collector_job", side_effect=RuntimeError("fail")):
            with pytest.raises(RuntimeError, match="fail"):
                scheduler.run_collector("hn")


# ---------------------------------------------------------------------------
# _run_collector_job internals
# ---------------------------------------------------------------------------

class TestRunCollectorJobFunction:
    def _mock_module(self, status="success", count=5):
        """Return a mock module with a mock collector class."""
        from collectors.base import BaseCollector, CollectorResult

        class MockCollector(BaseCollector):
            def fetch(self):
                return {}

            def parse(self, raw):
                return [{"id": i} for i in range(count)]

            def run(self_inner):
                from datetime import datetime
                ts = datetime.utcnow().isoformat()
                if status == "success":
                    return CollectorResult(
                        status="success",
                        collector="MockCollector",
                        timestamp=ts,
                        count=count,
                        data=[],
                    )
                else:
                    return CollectorResult(
                        status="error",
                        collector="MockCollector",
                        timestamp=ts,
                        error="Test error",
                    )

        mock_module = MagicMock()
        mock_module.MockCollector = MockCollector
        return mock_module

    def test_successful_run(self):
        dlq = InMemoryDLQ()
        set_dlq(dlq)
        mock_module = self._mock_module(status="success", count=3)

        with patch("importlib.import_module", return_value=mock_module):
            _run_collector_job("hn", 10)

        assert dlq.size() == 0

    def test_failed_run_sends_to_dlq(self):
        dlq = InMemoryDLQ()
        set_dlq(dlq)
        mock_module = self._mock_module(status="error")

        with patch("importlib.import_module", return_value=mock_module):
            _run_collector_job("hn", 10)

        assert dlq.size() == 1
        items = dlq.list_items()
        assert items[0].source == "hn"
        assert items[0].error_type == "CollectorError"

    def test_exception_sends_to_dlq_and_reraises(self):
        dlq = InMemoryDLQ()
        set_dlq(dlq)

        with patch("importlib.import_module", side_effect=ImportError("no module")):
            with pytest.raises(ImportError):
                _run_collector_job("nonexistent", 10)

        assert dlq.size() == 1
        items = dlq.list_items()
        assert items[0].error_type == "ImportError"


# ---------------------------------------------------------------------------
# Misfire / event handling
# ---------------------------------------------------------------------------

class TestEventHandling:
    def _make_event(self, code, job_id="collector_hn", exception=None):
        from apscheduler.events import JobExecutionEvent
        event = MagicMock(spec=JobExecutionEvent)
        event.code = code
        event.job_id = job_id
        event.scheduled_run_time = "2024-01-01T00:00:00"
        event.exception = exception
        return event

    def test_missed_event_logged_as_warning(self):
        config = _make_config()
        scheduler = BotScheduler(config=config)

        event = self._make_event(EVENT_JOB_MISSED)
        with patch.object(scheduler, "_scheduler") as mock_sched:
            mock_sched.running = True
            with patch("bot.scheduler.logger") as mock_logger:
                scheduler._on_job_event(event)
                mock_logger.warning.assert_called_once()
                call_args = mock_logger.warning.call_args[0][0]
                assert "missed" in call_args.lower() or "skip" in call_args.lower()

    def test_error_event_logged_as_error(self):
        config = _make_config()
        scheduler = BotScheduler(config=config)

        event = self._make_event(EVENT_JOB_ERROR, exception=ValueError("boom"))
        with patch("bot.scheduler.logger") as mock_logger:
            scheduler._on_job_event(event)
            mock_logger.error.assert_called_once()

    def test_executed_event_logged_as_debug(self):
        config = _make_config()
        scheduler = BotScheduler(config=config)

        event = self._make_event(EVENT_JOB_EXECUTED)
        with patch("bot.scheduler.logger") as mock_logger:
            scheduler._on_job_event(event)
            mock_logger.debug.assert_called_once()


# ---------------------------------------------------------------------------
# Health check integration
# ---------------------------------------------------------------------------

class TestHealthCheckIntegration:
    def test_health_check_registered_on_start(self):
        from observability import get_health_checker

        config = _make_config()
        scheduler = BotScheduler(config=config)
        scheduler.start()
        try:
            health = get_health_checker()
            result = health.check_health(include_checks=["scheduler"])
            assert len(result.checks) == 1
            assert result.checks[0].name == "scheduler"
        finally:
            scheduler.stop()

    def test_health_check_healthy_when_running(self):
        from observability import get_health_checker
        from observability.health import HealthStatus

        config = _make_config()
        scheduler = BotScheduler(config=config)
        scheduler.start()
        try:
            health = get_health_checker()
            result = health.check_health(include_checks=["scheduler"])
            assert result.checks[0].status == HealthStatus.HEALTHY
        finally:
            scheduler.stop()


# ---------------------------------------------------------------------------
# Config loading integration
# ---------------------------------------------------------------------------

class TestConfigIntegration:
    def test_scheduler_loads_config_from_path(self, tmp_path):
        import textwrap
        config_path = tmp_path / "config.yaml"
        config_path.write_text(textwrap.dedent("""
            database:
              path: data/test.db
            collectors:
              rss:
                enabled: true
                schedule: "*/30 * * * *"
                timeout: 20
        """))
        scheduler = BotScheduler(config_path=str(config_path))
        scheduler.start()
        try:
            names = scheduler.get_job_names()
            assert "rss" in names
        finally:
            scheduler.stop()

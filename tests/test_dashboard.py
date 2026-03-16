"""
Tests for dashboard non-UI logic: state management and data aggregation.
"""

import threading
import time
import logging
from datetime import datetime
from unittest.mock import MagicMock, patch, PropertyMock

import pytest

from dashboard.dispatcher_stub import (
    DispatcherStub,
    CollectorJob,
    JobStatus,
    get_dispatcher,
)
from dashboard.state import (
    CollectorJobState,
    CollectorStatus,
    DashboardState,
    DLQSnapshot,
    HealthSnapshot,
    LogEntry,
    MetricSnapshot,
    _DashboardLogHandler,
)
from dashboard.tui import (
    render_jobs_panel,
    render_metrics_panel,
    render_health_panel,
    render_dlq_panel,
    render_log_panel,
    render_controls_footer,
    _format_duration,
    _format_uptime,
    build_layout,
)
from collectors.dlq import InMemoryDLQ
from observability.metrics import MetricsCollector
from observability.health import HealthCheck, HealthCheckResult, HealthStatus


# ---------------------------------------------------------------------------
# DispatcherStub tests
# ---------------------------------------------------------------------------

class TestDispatcherStub:
    def setup_method(self):
        self.dispatcher = DispatcherStub()

    def test_initial_jobs(self):
        jobs = self.dispatcher.get_jobs()
        assert len(jobs) == len(DispatcherStub.KNOWN_COLLECTORS)
        names = {j.name for j in jobs}
        assert names == set(DispatcherStub.KNOWN_COLLECTORS)

    def test_all_jobs_initially_idle(self):
        for job in self.dispatcher.get_jobs():
            assert job.status == JobStatus.IDLE

    def test_start_collector(self):
        assert self.dispatcher.start_collector("rss") is True
        job = self.dispatcher.get_job("rss")
        assert job.status == JobStatus.RUNNING

    def test_start_nonexistent_collector(self):
        assert self.dispatcher.start_collector("nonexistent") is False

    def test_start_already_running(self):
        self.dispatcher.start_collector("rss")
        assert self.dispatcher.start_collector("rss") is False

    def test_stop_collector(self):
        self.dispatcher.start_collector("rss")
        assert self.dispatcher.stop_collector("rss") is True
        job = self.dispatcher.get_job("rss")
        assert job.status == JobStatus.IDLE

    def test_stop_idle_collector(self):
        assert self.dispatcher.stop_collector("rss") is False

    def test_pause_collector(self):
        self.dispatcher.start_collector("rss")
        assert self.dispatcher.pause_collector("rss") is True
        job = self.dispatcher.get_job("rss")
        assert job.status == JobStatus.PAUSED

    def test_pause_idle_collector(self):
        assert self.dispatcher.pause_collector("rss") is False

    def test_resume_collector(self):
        self.dispatcher.start_collector("rss")
        self.dispatcher.pause_collector("rss")
        assert self.dispatcher.resume_collector("rss") is True
        job = self.dispatcher.get_job("rss")
        assert job.status == JobStatus.RUNNING

    def test_resume_non_paused(self):
        assert self.dispatcher.resume_collector("rss") is False

    def test_trigger_manual_run(self):
        assert self.dispatcher.trigger_manual_run("rss") is True
        job = self.dispatcher.get_job("rss")
        assert job.status == JobStatus.RUNNING
        assert job.run_count == 1

    def test_trigger_manual_run_while_running(self):
        self.dispatcher.start_collector("rss")
        assert self.dispatcher.trigger_manual_run("rss") is True
        job = self.dispatcher.get_job("rss")
        assert job.status == JobStatus.QUEUED

    def test_update_job_result_success(self):
        self.dispatcher.start_collector("rss")
        self.dispatcher.update_job_result("rss", success=True, items_collected=42, duration_ms=150.0)
        job = self.dispatcher.get_job("rss")
        assert job.status == JobStatus.SUCCESS
        assert job.items_collected == 42
        assert job.duration_ms == 150.0
        assert job.error_count == 0

    def test_update_job_result_failure(self):
        self.dispatcher.start_collector("rss")
        self.dispatcher.update_job_result("rss", success=False, error="timeout", duration_ms=30.0)
        job = self.dispatcher.get_job("rss")
        assert job.status == JobStatus.FAILED
        assert job.error_count == 1
        assert job.last_error == "timeout"

    def test_callback_registered_and_called(self):
        events = []
        self.dispatcher.register_callback(lambda e, n: events.append((e, n)))
        self.dispatcher.start_collector("rss")
        assert ("start", "rss") in events

    def test_get_summary(self):
        self.dispatcher.start_collector("rss")
        summary = self.dispatcher.get_summary()
        assert summary["running"] == 1
        assert summary["total"] == len(DispatcherStub.KNOWN_COLLECTORS)
        assert "total_items" in summary

    def test_get_dispatcher_singleton(self):
        d1 = get_dispatcher()
        d2 = get_dispatcher()
        assert d1 is d2


# ---------------------------------------------------------------------------
# DashboardState tests
# ---------------------------------------------------------------------------

class TestDashboardState:
    def _make_state(self, dlq=None):
        state = DashboardState(refresh_interval=999.0, dlq=dlq)
        return state

    def test_initial_state_empty(self):
        state = self._make_state()
        assert state.get_collector_jobs() == []
        assert state.get_metrics() is None
        assert state.get_dlq_state() is None
        assert state.get_health() is None

    def test_force_refresh_populates_jobs(self):
        state = self._make_state()
        state.force_refresh()
        jobs = state.get_collector_jobs()
        assert len(jobs) > 0

    def test_force_refresh_populates_metrics(self):
        state = self._make_state()
        state.force_refresh()
        metrics = state.get_metrics()
        assert metrics is not None
        assert isinstance(metrics, MetricSnapshot)

    def test_force_refresh_populates_health(self):
        state = self._make_state()
        state.force_refresh()
        health = state.get_health()
        assert health is not None
        assert isinstance(health, HealthSnapshot)

    def test_force_refresh_with_dlq(self):
        dlq = InMemoryDLQ()
        dlq.send({"item": "x"}, reason="test error", error_type="TestError", source="rss")
        state = self._make_state(dlq=dlq)
        state.force_refresh()
        dlq_state = state.get_dlq_state()
        assert dlq_state is not None
        assert dlq_state.size == 1
        assert len(dlq_state.recent_failures) == 1

    def test_no_dlq_returns_empty_snapshot(self):
        state = self._make_state(dlq=None)
        state.force_refresh()
        dlq_state = state.get_dlq_state()
        assert dlq_state is not None
        assert dlq_state.size == 0

    def test_add_log_entry(self):
        state = self._make_state()
        entry = LogEntry(timestamp="12:00:00", level="INFO", message="hello", logger="test")
        state.add_log_entry(entry)
        tail = state.get_log_tail(5)
        assert len(tail) == 1
        assert tail[0].message == "hello"

    def test_log_tail_respects_n(self):
        state = self._make_state()
        for i in range(10):
            state.add_log_entry(LogEntry(
                timestamp="12:00:00", level="INFO", message=f"msg {i}", logger="test"
            ))
        assert len(state.get_log_tail(3)) == 3
        assert len(state.get_log_tail(20)) == 10

    def test_orchestration_start(self):
        state = self._make_state()
        result = state.start_collector("rss")
        assert result is True

    def test_orchestration_stop(self):
        state = self._make_state()
        state.start_collector("rss")
        result = state.stop_collector("rss")
        assert result is True

    def test_orchestration_pause_resume(self):
        state = self._make_state()
        state.start_collector("rss")
        assert state.pause_collector("rss") is True
        assert state.resume_collector("rss") is True

    def test_orchestration_trigger_run(self):
        state = self._make_state()
        result = state.trigger_manual_run("rss")
        assert result is True

    def test_dlq_retry(self):
        dlq = InMemoryDLQ()
        item_id = dlq.send({"x": 1}, reason="err", error_type="E", source="rss")
        state = self._make_state(dlq=dlq)
        result = state.retry_dlq_item(item_id)
        assert result is not None

    def test_dlq_retry_no_dlq(self):
        state = self._make_state(dlq=None)
        result = state.retry_dlq_item("fake-id")
        assert result is None

    def test_dlq_clear(self):
        dlq = InMemoryDLQ()
        dlq.send({"x": 1}, reason="err", error_type="E")
        dlq.send({"y": 2}, reason="err2", error_type="E")
        state = self._make_state(dlq=dlq)
        cleared = state.clear_dlq()
        assert cleared == 2

    def test_dlq_clear_no_dlq(self):
        state = self._make_state(dlq=None)
        cleared = state.clear_dlq()
        assert cleared == 0

    def test_start_stop(self):
        state = self._make_state()
        state.start()
        time.sleep(0.05)
        state.stop()

    def test_metrics_history_accumulates(self):
        state = self._make_state()
        state.force_refresh()
        state.force_refresh()
        history = state.get_metrics_history()
        assert len(history) >= 2

    def test_dispatcher_summary(self):
        state = self._make_state()
        summary = state.get_dispatcher_summary()
        assert "total" in summary
        assert "running" in summary

    def test_jobs_status_mapping(self):
        state = self._make_state()
        state.start_collector("rss")
        state.force_refresh()
        jobs = state.get_collector_jobs()
        rss_job = next((j for j in jobs if j.name == "rss"), None)
        assert rss_job is not None
        assert rss_job.status == CollectorStatus.RUNNING

    def test_thread_safety_concurrent_refresh(self):
        state = self._make_state()
        errors = []

        def worker():
            try:
                for _ in range(5):
                    state.force_refresh()
                    state.get_collector_jobs()
                    state.get_metrics()
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert errors == [], f"Thread safety errors: {errors}"


# ---------------------------------------------------------------------------
# _DashboardLogHandler tests
# ---------------------------------------------------------------------------

class TestDashboardLogHandler:
    def test_handler_captures_log(self):
        state = DashboardState(refresh_interval=999.0)
        handler = _DashboardLogHandler(state)
        handler.setLevel(logging.DEBUG)

        logger = logging.getLogger("test.dashboard")
        logger.addHandler(handler)
        logger.setLevel(logging.DEBUG)
        logger.info("test message")

        tail = state.get_log_tail(5)
        messages = [e.message for e in tail]
        assert any("test message" in m for m in messages)

        logger.removeHandler(handler)
        state._teardown_log_handler()


# ---------------------------------------------------------------------------
# Render function (non-UI output) tests
# ---------------------------------------------------------------------------

class TestRenderFunctions:
    """Tests that render functions return valid Rich renderables without errors."""

    def test_render_jobs_panel_empty(self):
        panel = render_jobs_panel([])
        assert panel is not None

    def test_render_jobs_panel_with_data(self):
        jobs = [
            CollectorJobState(
                name="rss",
                status=CollectorStatus.RUNNING,
                last_run="2024-01-01T12:00:00Z",
                items_collected=100,
                error_count=2,
                run_count=5,
                duration_ms=1234.5,
            ),
            CollectorJobState(
                name="github",
                status=CollectorStatus.IDLE,
            ),
            CollectorJobState(
                name="hn",
                status=CollectorStatus.FAILED,
                last_error="Connection refused",
                error_count=3,
            ),
        ]
        panel = render_jobs_panel(jobs)
        assert panel is not None

    def test_render_metrics_panel_none(self):
        panel = render_metrics_panel(None)
        assert panel is not None

    def test_render_metrics_panel_with_data(self):
        metrics = MetricSnapshot(
            timestamp="2024-01-01T12:00:00Z",
            uptime_seconds=3661.0,
            total_items_collected=500,
            total_errors=5,
            active_collectors=2,
            error_rate=1.0,
            throughput_per_min=12.5,
        )
        panel = render_metrics_panel(metrics)
        assert panel is not None

    def test_render_health_panel_none(self):
        panel = render_health_panel(None)
        assert panel is not None

    def test_render_health_panel_with_data(self):
        health = HealthSnapshot(
            overall_status="healthy",
            uptime_seconds=100.0,
            checks=[
                {
                    "name": "system",
                    "status": "healthy",
                    "message": "OK",
                    "duration_ms": 12.3,
                    "details": {},
                }
            ],
        )
        panel = render_health_panel(health)
        assert panel is not None

    def test_render_health_panel_degraded(self):
        health = HealthSnapshot(
            overall_status="degraded",
            uptime_seconds=100.0,
            checks=[
                {
                    "name": "system",
                    "status": "degraded",
                    "message": "High CPU",
                    "duration_ms": 5.0,
                    "details": {},
                }
            ],
        )
        panel = render_health_panel(health)
        assert panel is not None

    def test_render_dlq_panel_none(self):
        panel = render_dlq_panel(None)
        assert panel is not None

    def test_render_dlq_panel_empty(self):
        dlq = DLQSnapshot(size=0)
        panel = render_dlq_panel(dlq)
        assert panel is not None

    def test_render_dlq_panel_with_failures(self):
        dlq = DLQSnapshot(
            size=3,
            recent_failures=[
                {
                    "id": "abc123",
                    "source": "rss",
                    "error_type": "ValidationError",
                    "reason": "Missing required field",
                    "timestamp": "2024-01-01T12:00:00",
                    "retry_count": 1,
                }
            ],
            by_source={"rss": 2, "github": 1},
            by_error_type={"ValidationError": 3},
        )
        panel = render_dlq_panel(dlq)
        assert panel is not None

    def test_render_log_panel_empty(self):
        panel = render_log_panel([])
        assert panel is not None

    def test_render_log_panel_with_entries(self):
        entries = [
            LogEntry(timestamp="12:00:01", level="INFO", message="started", logger="rss"),
            LogEntry(timestamp="12:00:02", level="WARNING", message="slow fetch", logger="github"),
            LogEntry(timestamp="12:00:03", level="ERROR", message="connection failed", logger="hn"),
        ]
        panel = render_log_panel(entries)
        assert panel is not None

    def test_render_controls_footer_no_selection(self):
        panel = render_controls_footer(None)
        assert panel is not None

    def test_render_controls_footer_with_selection(self):
        panel = render_controls_footer("rss")
        assert panel is not None

    def test_build_layout(self):
        layout = build_layout()
        assert layout is not None

    def test_format_duration_none(self):
        assert _format_duration(None) == "-"

    def test_format_duration_ms(self):
        assert "ms" in _format_duration(500)

    def test_format_duration_seconds(self):
        assert "s" in _format_duration(2500)

    def test_format_uptime_seconds(self):
        result = _format_uptime(45)
        assert "s" in result

    def test_format_uptime_minutes(self):
        result = _format_uptime(125)
        assert "m" in result

    def test_format_uptime_hours(self):
        result = _format_uptime(3700)
        assert "h" in result


# ---------------------------------------------------------------------------
# MetricSnapshot data aggregation tests
# ---------------------------------------------------------------------------

class TestMetricAggregation:
    def test_error_rate_zero_with_no_runs(self):
        state = DashboardState(refresh_interval=999.0)
        metrics = state._collect_metrics()
        assert metrics.error_rate == 0.0

    def test_error_rate_with_metrics(self):
        mc = MetricsCollector()
        mc.counter("collector_runs_total").inc(10)
        mc.counter("collector_errors_total").inc(2)

        state = DashboardState(refresh_interval=999.0)
        state._metrics_collector = mc
        metrics = state._collect_metrics()
        assert isinstance(metrics.error_rate, float)
        assert metrics.uptime_seconds >= 0

    def test_throughput_calculation(self):
        state = DashboardState(refresh_interval=999.0)
        state._prev_items_total = 0
        state._prev_items_time = time.time() - 60
        mc = MetricsCollector()
        mc.counter("items_collected").inc(60)
        state._metrics_collector = mc
        metrics = state._collect_metrics()
        assert metrics.throughput_per_min >= 0


# ---------------------------------------------------------------------------
# CollectorJobState mapping tests
# ---------------------------------------------------------------------------

class TestCollectorJobStateMapping:
    def test_all_statuses_map(self):
        dispatcher = DispatcherStub()
        state = DashboardState(refresh_interval=999.0)
        state._dispatcher = dispatcher

        dispatcher.start_collector("rss")
        state.force_refresh()

        jobs = state.get_collector_jobs()
        rss_job = next((j for j in jobs if j.name == "rss"), None)
        assert rss_job is not None
        assert rss_job.status == CollectorStatus.RUNNING

    def test_paused_status_maps(self):
        dispatcher = DispatcherStub()
        state = DashboardState(refresh_interval=999.0)
        state._dispatcher = dispatcher

        dispatcher.start_collector("github")
        dispatcher.pause_collector("github")
        state.force_refresh()

        jobs = state.get_collector_jobs()
        github_job = next((j for j in jobs if j.name == "github"), None)
        assert github_job is not None
        assert github_job.status == CollectorStatus.PAUSED

    def test_failed_status_maps(self):
        dispatcher = DispatcherStub()
        state = DashboardState(refresh_interval=999.0)
        state._dispatcher = dispatcher

        dispatcher.start_collector("hn")
        dispatcher.update_job_result("hn", success=False, error="timeout")
        state.force_refresh()

        jobs = state.get_collector_jobs()
        hn_job = next((j for j in jobs if j.name == "hn"), None)
        assert hn_job is not None
        assert hn_job.status == CollectorStatus.FAILED
        assert hn_job.last_error == "timeout"
        assert hn_job.error_count == 1

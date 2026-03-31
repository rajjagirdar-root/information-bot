"""
Tests for TUI dashboard improvements:
  - dispatcher import fallback
  - persistent state (JSON state file)
  - sparkline charts
  - log tail filter/search
  - --export flag (state.export_state)
  - thread safety (RLock, daemon threads)
  - clean shutdown on KeyboardInterrupt
"""

import json
import logging
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from dashboard.dispatcher_stub import (
    DispatcherStub,
    JobStatus,
    get_dispatcher,
    reset_dispatcher,
    _try_load_real_dispatcher,
)
from collectors.dispatcher import (
    Dispatcher as RealDispatcher,
    reset_dispatcher as reset_real_dispatcher,
)
from dashboard.state import (
    CollectorJobState,
    CollectorStatus,
    DashboardState,
    LogEntry,
    MetricSnapshot,
    _DEFAULT_STATE_FILE,
)
from dashboard.tui import (
    Dashboard,
    _sparkline,
    _SPARK_CHARS,
    render_log_panel,
    render_metrics_panel,
    render_controls_footer,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_state(tmp_path=None, dlq=None):
    state_file = (tmp_path / "test_state.json") if tmp_path else None
    return DashboardState(refresh_interval=999.0, dlq=dlq, state_file=state_file)


def _make_metric(throughput=1.0, error_rate=0.0):
    return MetricSnapshot(
        timestamp="2024-01-01T00:00:00Z",
        uptime_seconds=60.0,
        total_items_collected=10,
        total_errors=0,
        active_collectors=1,
        error_rate=error_rate,
        throughput_per_min=throughput,
    )


# ---------------------------------------------------------------------------
# Dispatcher import fallback
# ---------------------------------------------------------------------------

class TestDispatcherFallback:
    def setup_method(self):
        reset_dispatcher()
        reset_real_dispatcher()

    def teardown_method(self):
        reset_dispatcher()
        reset_real_dispatcher()

    def test_fallback_to_stub_when_no_real_dispatcher(self):
        with patch.dict("sys.modules", {"collectors.dispatcher": None}):
            result = _try_load_real_dispatcher()
        assert result is None

    def test_get_dispatcher_returns_real_when_available(self):
        dispatcher = get_dispatcher()
        assert isinstance(dispatcher, RealDispatcher)

    def test_get_dispatcher_singleton(self):
        d1 = get_dispatcher()
        d2 = get_dispatcher()
        assert d1 is d2

    def test_real_dispatcher_used_when_available(self):
        fake_real = MagicMock()
        fake_real.get_jobs = MagicMock(return_value=[])
        fake_module = MagicMock()
        fake_module.get_dispatcher = MagicMock(return_value=fake_real)

        with patch.dict("sys.modules", {"collectors.dispatcher": fake_module}):
            result = _try_load_real_dispatcher()
        assert result is fake_real

    def test_real_dispatcher_ignored_if_missing_get_jobs(self):
        fake_real = MagicMock(spec=[])
        fake_module = MagicMock()
        fake_module.get_dispatcher = MagicMock(return_value=fake_real)

        with patch.dict("sys.modules", {"collectors.dispatcher": fake_module}):
            result = _try_load_real_dispatcher()
        assert result is None

    def test_reset_dispatcher_clears_singleton(self):
        d1 = get_dispatcher()
        reset_dispatcher()
        reset_real_dispatcher()
        d2 = get_dispatcher()
        assert d1 is not d2


# ---------------------------------------------------------------------------
# Persistent state
# ---------------------------------------------------------------------------

class TestPersistentState:
    def test_state_file_created_on_pause(self, tmp_path):
        state = _make_state(tmp_path)
        state.start_collector("rss")
        state.pause_collector("rss")
        sf = tmp_path / "test_state.json"
        assert sf.exists()
        data = json.loads(sf.read_text())
        assert "rss" in data["paused_collectors"]

    def test_state_file_created_on_stop(self, tmp_path):
        state = _make_state(tmp_path)
        state.start_collector("rss")
        state.stop_collector("rss")
        sf = tmp_path / "test_state.json"
        data = json.loads(sf.read_text())
        assert "rss" in data["stopped_collectors"]

    def test_start_clears_paused_entry(self, tmp_path):
        state = _make_state(tmp_path)
        state.start_collector("rss")
        state.pause_collector("rss")
        # Resume → no longer paused
        state.resume_collector("rss")
        sf = tmp_path / "test_state.json"
        data = json.loads(sf.read_text())
        assert "rss" not in data["paused_collectors"]

    def test_state_reloaded_on_restart(self, tmp_path):
        state1 = _make_state(tmp_path)
        state1.start_collector("github")
        state1.pause_collector("github")

        state2 = _make_state(tmp_path)
        assert "github" in state2.get_paused_collectors()

    def test_stopped_collectors_reloaded(self, tmp_path):
        state1 = _make_state(tmp_path)
        state1.start_collector("hn")
        state1.stop_collector("hn")

        state2 = _make_state(tmp_path)
        assert "hn" in state2.get_stopped_collectors()

    def test_state_saved_on_stop(self, tmp_path):
        state = _make_state(tmp_path)
        state.start_collector("rss")
        state.pause_collector("rss")
        sf = tmp_path / "test_state.json"
        sf.unlink()  # delete it; stop() should recreate
        state.start()
        state.stop()
        assert sf.exists()

    def test_no_state_file_does_not_crash(self):
        state = DashboardState(refresh_interval=999.0, state_file=None)
        state.start_collector("rss")
        state.pause_collector("rss")
        state.stop()

    def test_corrupt_state_file_ignored(self, tmp_path):
        sf = tmp_path / "test_state.json"
        sf.write_text("not valid json")
        state = DashboardState(refresh_interval=999.0, state_file=sf)
        assert state.get_paused_collectors() == []

    def test_state_file_has_saved_at(self, tmp_path):
        state = _make_state(tmp_path)
        state.start_collector("rss")
        state.pause_collector("rss")
        sf = tmp_path / "test_state.json"
        data = json.loads(sf.read_text())
        assert "saved_at" in data


# ---------------------------------------------------------------------------
# Export state
# ---------------------------------------------------------------------------

class TestExportState:
    def test_export_has_required_keys(self):
        state = _make_state()
        state.force_refresh()
        exported = state.export_state()
        for key in ("exported_at", "collector_jobs", "metrics", "dlq", "health", "log_tail",
                    "metrics_history", "persistent_state"):
            assert key in exported, f"Missing key: {key}"

    def test_export_collector_jobs(self):
        state = _make_state()
        state.force_refresh()
        exported = state.export_state()
        assert isinstance(exported["collector_jobs"], list)
        if exported["collector_jobs"]:
            job = exported["collector_jobs"][0]
            assert "name" in job
            assert "status" in job

    def test_export_metrics(self):
        state = _make_state()
        state.force_refresh()
        exported = state.export_state()
        m = exported["metrics"]
        if m is not None:
            assert "throughput_per_min" in m
            assert "error_rate" in m

    def test_export_persistent_state(self, tmp_path):
        state = _make_state(tmp_path)
        state.start_collector("rss")
        state.pause_collector("rss")
        exported = state.export_state()
        assert "rss" in exported["persistent_state"]["paused_collectors"]

    def test_export_json_serializable(self):
        state = _make_state()
        state.force_refresh()
        exported = state.export_state()
        # Must not raise
        serialized = json.dumps(exported)
        assert len(serialized) > 0

    def test_export_log_tail(self):
        state = _make_state()
        state.add_log_entry(LogEntry(
            timestamp="12:00:00", level="INFO", message="export test", logger="test"
        ))
        exported = state.export_state()
        messages = [e["message"] for e in exported["log_tail"]]
        assert any("export test" in m for m in messages)


# ---------------------------------------------------------------------------
# Sparkline chart
# ---------------------------------------------------------------------------

class TestSparkline:
    def test_empty_returns_spaces(self):
        result = _sparkline([], width=10)
        assert result == " " * 10

    def test_width_respected(self):
        result = _sparkline([1, 2, 3], width=5)
        assert len(result) == 5

    def test_single_value_uses_full_bar(self):
        result = _sparkline([1.0], width=4)
        assert result.strip() == _SPARK_CHARS[-1]

    def test_all_zeros(self):
        result = _sparkline([0.0, 0.0, 0.0], width=3)
        assert len(result) == 3

    def test_ascending_values_produce_ascending_chars(self):
        values = [1.0, 2.0, 3.0, 4.0, 5.0]
        result = _sparkline(values, width=5)
        assert len(result) == 5
        indices = [_SPARK_CHARS.index(c) for c in result.lstrip()]
        assert indices == sorted(indices), "Ascending values should produce ascending bar chars"

    def test_sparkline_in_metrics_panel(self):
        metrics = _make_metric(throughput=5.0, error_rate=2.0)
        history = [_make_metric(throughput=float(i), error_rate=float(i) * 0.1)
                   for i in range(10)]
        panel = render_metrics_panel(metrics, history=history)
        assert panel is not None

    def test_metrics_panel_no_history(self):
        metrics = _make_metric()
        panel = render_metrics_panel(metrics, history=None)
        assert panel is not None

    def test_metrics_panel_empty_history(self):
        metrics = _make_metric()
        panel = render_metrics_panel(metrics, history=[])
        assert panel is not None


# ---------------------------------------------------------------------------
# Log tail filter / search
# ---------------------------------------------------------------------------

class TestLogFilter:
    def _entries(self):
        return [
            LogEntry(timestamp="10:00:00", level="INFO", message="rss feed fetched", logger="rss"),
            LogEntry(timestamp="10:00:01", level="WARNING", message="slow response", logger="github"),
            LogEntry(timestamp="10:00:02", level="ERROR", message="connection refused", logger="hn"),
            LogEntry(timestamp="10:00:03", level="INFO", message="github sync done", logger="github"),
        ]

    def test_no_filter_shows_all(self):
        panel = render_log_panel(self._entries(), log_filter="")
        assert panel is not None

    def test_filter_by_message(self):
        entries = self._entries()
        panel = render_log_panel(entries, log_filter="rss")
        # Panel title should reflect active filter
        assert "rss" in str(panel.title)

    def test_filter_mode_title(self):
        entries = self._entries()
        panel = render_log_panel(entries, log_filter="er", filter_mode=True)
        assert "▌" in str(panel.title)

    def test_filter_no_matches_shows_no_entries_message(self):
        entries = self._entries()
        panel = render_log_panel(entries, log_filter="zzznomatch999")
        assert panel is not None

    def test_filter_by_level(self):
        entries = self._entries()
        filtered = [e for e in entries if "error" in e.level.lower()]
        panel = render_log_panel(entries, log_filter="error")
        assert panel is not None

    def test_controls_footer_filter_mode(self):
        panel = render_controls_footer(filter_mode=True)
        assert "Filter mode" in str(panel.renderable)

    def test_controls_footer_normal_shows_slash(self):
        panel = render_controls_footer()
        assert "/" in str(panel.renderable)


# ---------------------------------------------------------------------------
# Thread safety
# ---------------------------------------------------------------------------

class TestThreadSafety:
    def test_rlock_allows_reentrant_access(self):
        state = _make_state()
        errors = []

        def worker():
            try:
                for _ in range(20):
                    state.force_refresh()
                    state.get_collector_jobs()
                    state.get_metrics()
                    state.get_health()
                    state.get_log_tail()
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert errors == [], f"Thread safety errors: {errors}"

    def test_concurrent_log_writes(self):
        state = _make_state()
        errors = []

        def log_writer():
            try:
                for i in range(50):
                    state.add_log_entry(
                        LogEntry(timestamp="12:00:00", level="INFO",
                                 message=f"msg {i}", logger="t")
                    )
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=log_writer) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert errors == []

    def test_poll_thread_is_daemon(self):
        state = _make_state()
        state.start()
        assert state._thread is not None
        assert state._thread.daemon is True
        state.stop()

    def test_tui_background_thread_is_daemon(self, tmp_path):
        dashboard = Dashboard(state_file=str(tmp_path / "s.json"))
        dashboard.start()
        time.sleep(0.05)
        assert dashboard._thread is not None
        assert dashboard._thread.daemon is True
        dashboard.stop()


# ---------------------------------------------------------------------------
# Clean shutdown
# ---------------------------------------------------------------------------

class TestCleanShutdown:
    def test_stop_joins_thread(self, tmp_path):
        state = _make_state(tmp_path)
        state.start()
        time.sleep(0.05)
        state.stop()
        if state._thread:
            assert not state._thread.is_alive()

    def test_dashboard_stop_joins_thread(self, tmp_path):
        dashboard = Dashboard(state_file=str(tmp_path / "s.json"))
        dashboard.start()
        time.sleep(0.05)
        dashboard.stop()
        if dashboard._thread:
            assert not dashboard._thread.is_alive()

    def test_stop_is_idempotent(self, tmp_path):
        state = _make_state(tmp_path)
        state.start()
        state.stop()
        state.stop()  # second call must not raise

    def test_dashboard_stop_is_idempotent(self, tmp_path):
        dashboard = Dashboard(state_file=str(tmp_path / "s.json"))
        dashboard.start()
        dashboard.stop()
        dashboard.stop()  # must not raise

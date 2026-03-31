"""
Tests for shared DLQ singleton, disk persistence, dashboard wiring,
and DLQ Prometheus metric.
"""

import os
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

from collectors.dlq import (
    InMemoryDLQ,
    FileDLQ,
    get_dlq,
    set_dlq,
)


@pytest.fixture(autouse=True)
def reset_dlq_singleton():
    """Reset the shared DLQ singleton before and after each test."""
    original = get_dlq()
    yield
    set_dlq(original)


class TestSharedDLQSingleton:
    def test_get_dlq_returns_same_instance(self):
        """get_dlq() must return the same object on repeated calls."""
        a = get_dlq()
        b = get_dlq()
        assert a is b

    def test_scheduler_and_api_share_instance(self):
        """Scheduler side and API side must operate on the same DLQ."""
        from collectors.dlq import get_dlq as scheduler_get_dlq
        from api.server import get_dlq as api_get_dlq

        scheduler_dlq = scheduler_get_dlq()
        api_dlq = api_get_dlq()
        assert scheduler_dlq is api_dlq

    def test_item_written_by_scheduler_visible_via_api(self):
        """An item sent via the scheduler-side DLQ is visible via the API-side DLQ."""
        fresh = InMemoryDLQ()
        set_dlq(fresh)

        from collectors.dlq import get_dlq as scheduler_get_dlq
        from api.server import get_dlq as api_get_dlq

        item_id = scheduler_get_dlq().send(
            {"collector": "hn"}, reason="test", error_type="TestError"
        )
        item = api_get_dlq().get(item_id)
        assert item is not None
        assert item.reason == "test"

    def test_set_dlq_replaces_singleton(self):
        """set_dlq() should replace the shared instance."""
        new_dlq = InMemoryDLQ()
        set_dlq(new_dlq)
        assert get_dlq() is new_dlq


class TestFileDLQPersistence:
    def test_file_dlq_selected_when_env_var_set(self):
        """When DLQ_DIR env var is set, get_dlq() returns a FileDLQ."""
        with tempfile.TemporaryDirectory() as tmpdir:
            set_dlq(None)  # clear singleton so it is re-created
            with patch.dict(os.environ, {"DLQ_DIR": tmpdir}):
                dlq = get_dlq()
                assert isinstance(dlq, FileDLQ)

    def test_in_memory_dlq_selected_without_env_var(self):
        """Without DLQ_DIR, get_dlq() returns an InMemoryDLQ."""
        set_dlq(None)
        env = {k: v for k, v in os.environ.items() if k != "DLQ_DIR"}
        with patch.dict(os.environ, env, clear=True):
            dlq = get_dlq()
            assert isinstance(dlq, InMemoryDLQ)

    def test_file_dlq_persists_items(self):
        """FileDLQ items survive a re-open of the same directory."""
        with tempfile.TemporaryDirectory() as tmpdir:
            dlq1 = FileDLQ(directory=tmpdir)
            item_id = dlq1.send({"x": 1}, reason="fail", error_type="TestError")

            dlq2 = FileDLQ(directory=tmpdir)
            item = dlq2.get(item_id)
            assert item is not None
            assert item.reason == "fail"


class TestDashboardDLQWiring:
    def test_dashboard_state_uses_shared_dlq_by_default(self):
        """DashboardState() with no dlq arg should use the shared singleton."""
        fresh = InMemoryDLQ()
        set_dlq(fresh)

        from dashboard.state import DashboardState
        state = DashboardState()
        assert state._dlq is fresh

    def test_dashboard_dlq_snapshot_reflects_shared_dlq(self):
        """DashboardState snapshot should show items from the shared DLQ."""
        fresh = InMemoryDLQ()
        set_dlq(fresh)
        fresh.send({"c": "hn"}, reason="err", error_type="E", source="hn")

        from dashboard.state import DashboardState
        state = DashboardState()
        state._refresh()
        snapshot = state.get_dlq_state()
        assert snapshot is not None
        assert snapshot.size == 1

    def test_dashboard_accepts_explicit_dlq(self):
        """DashboardState should accept an explicitly provided DLQ."""
        explicit = InMemoryDLQ()
        from dashboard.state import DashboardState
        state = DashboardState(dlq=explicit)
        assert state._dlq is explicit


class TestDLQPrometheusMetric:
    def test_dlq_size_gauge_updated_by_dashboard(self):
        """Dashboard refresh should update the dlq.size Prometheus gauge."""
        from observability.metrics import get_metrics_collector
        fresh = InMemoryDLQ()
        set_dlq(fresh)
        fresh.send({"c": "hn"}, reason="err", error_type="E")
        fresh.send({"c": "rss"}, reason="err2", error_type="E")

        from dashboard.state import DashboardState
        state = DashboardState()
        state._refresh()

        metrics = get_metrics_collector()
        gauge_val = metrics.gauge("dlq.size").get()
        assert gauge_val == 2.0

"""
Tests for the HTTP API layer (api/server.py).

Uses FastAPI TestClient (backed by httpx) for synchronous testing — no live server needed.
"""

import time
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from api.server import (
    create_app,
    set_dlq,
    register_collector,
    set_scheduler_status,
    get_dlq,
    _collector_registry,
    _scheduler_status,
    _registry_lock,
    _scheduler_lock,
    _post_limiter,
)
from collectors.dlq import InMemoryDLQ
from observability.health import get_health_checker, HealthCheck


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def reset_state():
    """Reset shared module state before each test."""
    # Reset DLQ
    set_dlq(InMemoryDLQ())
    # Reset collector registry
    with _registry_lock:
        _collector_registry.clear()
    # Reset scheduler status
    with _scheduler_lock:
        _scheduler_status.clear()
    # Reset rate limiter
    _post_limiter._store.clear()
    yield


@pytest.fixture()
def client():
    app = create_app()
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def populated_dlq():
    """DLQ pre-populated with two items."""
    dlq = InMemoryDLQ()
    id1 = dlq.send(
        data={"url": "https://example.com/1"},
        reason="Timeout",
        error_type="TimeoutError",
        source="rss",
    )
    id2 = dlq.send(
        data={"url": "https://example.com/2"},
        reason="Parse failed",
        error_type="ParseError",
        source="github",
    )
    set_dlq(dlq)
    return dlq, id1, id2


# ---------------------------------------------------------------------------
# GET /health
# ---------------------------------------------------------------------------


class TestHealthEndpoint:
    def test_health_returns_200(self, client):
        resp = client.get("/health")
        assert resp.status_code == 200

    def test_health_response_structure(self, client):
        data = client.get("/health").json()
        assert "status" in data
        assert "timestamp" in data
        assert "uptime_seconds" in data

    def test_health_status_is_healthy(self, client):
        data = client.get("/health").json()
        assert data["status"] == "healthy"

    def test_health_uptime_is_non_negative(self, client):
        data = client.get("/health").json()
        assert data["uptime_seconds"] >= 0


# ---------------------------------------------------------------------------
# GET /ready
# ---------------------------------------------------------------------------


class TestReadinessEndpoint:
    def test_ready_returns_200_when_no_checks(self, client):
        """With no registered checks the readiness is considered healthy."""
        resp = client.get("/ready")
        assert resp.status_code == 200

    def test_ready_response_has_checks_list(self, client):
        data = client.get("/ready").json()
        assert "checks" in data
        assert isinstance(data["checks"], list)

    def test_ready_includes_status_and_timestamp(self, client):
        data = client.get("/ready").json()
        assert "status" in data
        assert "timestamp" in data

    def test_ready_503_when_unhealthy_check_registered(self, client):
        from observability.health import HealthCheckResult, HealthStatus

        checker = get_health_checker()
        checker.register_check(
            "failing_check",
            lambda: HealthCheckResult(
                name="failing_check",
                status=HealthStatus.UNHEALTHY,
                message="Down",
            ),
        )
        try:
            resp = client.get("/ready")
            assert resp.status_code == 503
        finally:
            checker.unregister_check("failing_check")


# ---------------------------------------------------------------------------
# GET /metrics
# ---------------------------------------------------------------------------


class TestMetricsEndpoint:
    def test_metrics_returns_200(self, client):
        resp = client.get("/metrics")
        assert resp.status_code == 200

    def test_metrics_content_type_is_text_plain(self, client):
        resp = client.get("/metrics")
        assert "text/plain" in resp.headers["content-type"]

    def test_metrics_reflects_recorded_data(self, client):
        from observability.metrics import get_metrics_collector

        mc = get_metrics_collector()
        mc.counter("test_api_counter", labels={"env": "test"}).inc(7)

        resp = client.get("/metrics")
        assert "test_api_counter" in resp.text


# ---------------------------------------------------------------------------
# GET /status
# ---------------------------------------------------------------------------


class TestStatusEndpoint:
    def test_status_returns_200(self, client):
        resp = client.get("/status")
        assert resp.status_code == 200

    def test_status_response_structure(self, client):
        data = client.get("/status").json()
        assert "timestamp" in data
        assert "scheduler" in data
        assert "collectors" in data

    def test_status_reflects_scheduler_state(self, client):
        set_scheduler_status({"running": True, "next_run": "soon"})
        data = client.get("/status").json()
        assert data["scheduler"]["running"] is True
        assert data["scheduler"]["next_run"] == "soon"

    def test_status_collectors_list_is_list(self, client):
        data = client.get("/status").json()
        assert isinstance(data["collectors"], list)


# ---------------------------------------------------------------------------
# GET /collectors
# ---------------------------------------------------------------------------


class TestListCollectorsEndpoint:
    def test_list_collectors_returns_200(self, client):
        resp = client.get("/collectors")
        assert resp.status_code == 200

    def test_list_collectors_empty_initially(self, client):
        data = client.get("/collectors").json()
        assert data == []

    def test_list_collectors_shows_registered(self, client):
        mock_cls = MagicMock()
        mock_cls.__name__ = "MockCollector"
        register_collector("mock", mock_cls, last_run={"status": "success", "timestamp": "2024-01-01T00:00:00Z", "count": 5})
        data = client.get("/collectors").json()
        assert len(data) == 1
        assert data[0]["name"] == "mock"
        assert data[0]["last_run_status"] == "success"
        assert data[0]["last_run_count"] == 5


# ---------------------------------------------------------------------------
# POST /collectors/{name}/run
# ---------------------------------------------------------------------------


class TestRunCollectorEndpoint:
    def test_run_unknown_collector_returns_404(self, client):
        resp = client.post("/collectors/nonexistent/run")
        assert resp.status_code == 404

    def test_run_collector_success(self, client):
        result_mock = MagicMock()
        result_mock.status = "success"
        result_mock.count = 10

        mock_instance = MagicMock()
        mock_instance.run.return_value = result_mock

        mock_cls = MagicMock(return_value=mock_instance)
        register_collector("test_collector", mock_cls)

        resp = client.post("/collectors/test_collector/run")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "success"
        assert data["collector"] == "test_collector"
        assert data["items_collected"] == 10

    def test_run_collector_handles_exception(self, client):
        mock_cls = MagicMock(side_effect=RuntimeError("network error"))
        register_collector("broken", mock_cls)

        resp = client.post("/collectors/broken/run")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "error"
        assert "network error" in data["error"]

    def test_run_collector_invalid_name_returns_422(self, client):
        resp = client.post("/collectors/../../etc/run")
        assert resp.status_code in (404, 422)

    def test_run_collector_updates_last_run(self, client):
        result_mock = MagicMock()
        result_mock.status = "success"
        result_mock.count = 3

        mock_instance = MagicMock()
        mock_instance.run.return_value = result_mock
        mock_cls = MagicMock(return_value=mock_instance)

        register_collector("updatable", mock_cls)
        client.post("/collectors/updatable/run")

        data = client.get("/collectors").json()
        col = next(c for c in data if c["name"] == "updatable")
        assert col["last_run_status"] == "success"


# ---------------------------------------------------------------------------
# GET /dlq
# ---------------------------------------------------------------------------


class TestDLQGetEndpoint:
    def test_dlq_empty_returns_200(self, client):
        resp = client.get("/dlq")
        assert resp.status_code == 200
        data = resp.json()
        assert data["items"] == []

    def test_dlq_returns_items(self, client, populated_dlq):
        _, id1, id2 = populated_dlq
        data = client.get("/dlq").json()
        assert len(data["items"]) == 2

    def test_dlq_item_has_expected_fields(self, client, populated_dlq):
        _, id1, _ = populated_dlq
        data = client.get("/dlq").json()
        item = next(i for i in data["items"] if i["id"] == id1)
        assert "id" in item
        assert "reason" in item
        assert "error_type" in item
        assert "timestamp" in item
        assert "retry_count" in item
        assert "max_retries" in item

    def test_dlq_stats_are_present(self, client, populated_dlq):
        data = client.get("/dlq").json()
        assert "stats" in data
        assert data["stats"]["total_items"] == 2

    def test_dlq_limit_query_param(self, client, populated_dlq):
        data = client.get("/dlq?limit=1").json()
        assert len(data["items"]) == 1

    def test_dlq_filter_by_source(self, client, populated_dlq):
        data = client.get("/dlq?source=rss").json()
        assert len(data["items"]) == 1
        assert data["items"][0]["source"] == "rss"

    def test_dlq_invalid_limit_returns_422(self, client):
        resp = client.get("/dlq?limit=0")
        assert resp.status_code == 422

    def test_dlq_no_sensitive_data_in_item_data_field(self, client, populated_dlq):
        """DLQItemResponse deliberately omits the raw `data` field."""
        data = client.get("/dlq").json()
        for item in data["items"]:
            assert "data" not in item


# ---------------------------------------------------------------------------
# POST /dlq/{id}/retry
# ---------------------------------------------------------------------------


class TestDLQRetryEndpoint:
    def test_retry_nonexistent_item_returns_404(self, client):
        resp = client.post("/dlq/nonexistent-id/retry")
        assert resp.status_code == 404

    def test_retry_increments_count(self, client, populated_dlq):
        dlq, id1, _ = populated_dlq
        resp = client.post(f"/dlq/{id1}/retry")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "retried"
        assert data["retry_count"] == 1

    def test_retry_exhausted_item(self, client):
        dlq = InMemoryDLQ()
        item_id = dlq.send(
            data={"x": 1},
            reason="bad",
            error_type="E",
            max_retries=1,
        )
        # Exhaust retries
        dlq.retry(item_id)
        dlq.retry(item_id)  # This removes the item
        set_dlq(dlq)

        resp = client.post(f"/dlq/{item_id}/retry")
        assert resp.status_code == 404

    def test_retry_invalid_id_returns_422_or_404(self, client):
        resp = client.post("/dlq/../../etc/retry")
        assert resp.status_code in (404, 422)


# ---------------------------------------------------------------------------
# DELETE /dlq
# ---------------------------------------------------------------------------


class TestDLQClearEndpoint:
    def test_clear_empty_dlq_returns_200(self, client):
        resp = client.delete("/dlq")
        assert resp.status_code == 200
        data = resp.json()
        assert data["cleared"] == 0

    def test_clear_removes_all_items(self, client, populated_dlq):
        resp = client.delete("/dlq")
        assert resp.status_code == 200
        data = resp.json()
        assert data["cleared"] == 2

        remaining = client.get("/dlq").json()
        assert remaining["items"] == []

    def test_clear_with_older_than_days(self, client, populated_dlq):
        resp = client.delete("/dlq?older_than_days=365")
        assert resp.status_code == 200

    def test_clear_returns_message(self, client):
        resp = client.delete("/dlq")
        data = resp.json()
        assert "message" in data

    def test_clear_invalid_older_than_days_returns_422(self, client):
        resp = client.delete("/dlq?older_than_days=0")
        assert resp.status_code == 422


# ---------------------------------------------------------------------------
# Rate limiting on POST endpoints
# ---------------------------------------------------------------------------


class TestRateLimiting:
    def test_post_rate_limit_triggers(self, client):
        """After 10 rapid POST requests the 11th should be 429."""
        from api import server as api_server

        # Reset rate limiter state
        api_server._post_limiter._store.clear()

        mock_cls = MagicMock(side_effect=RuntimeError("fail"))
        register_collector("rl_test", mock_cls)

        responses = []
        for _ in range(12):
            r = client.post("/collectors/rl_test/run")
            responses.append(r.status_code)

        assert 429 in responses


# ---------------------------------------------------------------------------
# Input validation
# ---------------------------------------------------------------------------


class TestInputValidation:
    def test_dlq_limit_must_be_at_least_1(self, client):
        assert client.get("/dlq?limit=0").status_code == 422

    def test_dlq_limit_must_be_at_most_1000(self, client):
        assert client.get("/dlq?limit=1001").status_code == 422

    def test_older_than_days_must_be_positive(self, client):
        assert client.delete("/dlq?older_than_days=-1").status_code == 422

    def test_collector_name_path_injection(self, client):
        resp = client.post("/collectors/%2F%2Fetc%2Fpasswd/run")
        assert resp.status_code in (404, 422)

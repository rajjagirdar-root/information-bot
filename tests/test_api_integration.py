"""
Integration tests for the HTTP API layer.

These tests spin up a REAL uvicorn server (via APIServer) and hit it with
httpx — exercising the full network stack, not just TestClient.

The server binds to a random localhost port for each test session and is
shared across all tests in this module (module-scoped fixture).
"""

import socket
import time

import httpx
import pytest

from api.server import (
    APIServer,
    set_dlq,
    register_collector,
    set_scheduler_status,
    set_api_key,
    _collector_registry,
    _scheduler_status,
    _registry_lock,
    _scheduler_lock,
    _post_limiter,
    _delete_dlq_limiter,
)
from collectors.dlq import InMemoryDLQ


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ---------------------------------------------------------------------------
# Module-scoped server + client fixtures
# ---------------------------------------------------------------------------

_INTEGRATION_API_KEY = "integration-test-key"


@pytest.fixture(scope="module")
def live_server():
    """Start a real uvicorn server once for the whole module."""
    # Reset state before spinning up
    set_dlq(InMemoryDLQ())
    with _registry_lock:
        _collector_registry.clear()
    with _scheduler_lock:
        _scheduler_status.clear()
    _post_limiter._store.clear()
    _delete_dlq_limiter._store.clear()
    set_api_key(_INTEGRATION_API_KEY)

    port = _free_port()
    server = APIServer(host="127.0.0.1", port=port, config={"api": {"api_key": _INTEGRATION_API_KEY}})
    server.start()
    started = server.wait_ready(timeout=10.0)
    assert started, f"Server did not start on port {port}"

    yield f"http://127.0.0.1:{port}"

    server.stop(drain_timeout=5.0)


@pytest.fixture(scope="module")
def http(live_server):
    """httpx client pointed at the live server, with the test API key."""
    with httpx.Client(base_url=live_server, timeout=10.0, headers={"X-API-Key": _INTEGRATION_API_KEY}) as client:
        yield client


# ---------------------------------------------------------------------------
# State reset between tests (function-scoped)
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def reset_state_integration():
    set_dlq(InMemoryDLQ())
    with _registry_lock:
        _collector_registry.clear()
    with _scheduler_lock:
        _scheduler_status.clear()
    _post_limiter._store.clear()
    _delete_dlq_limiter._store.clear()
    set_api_key(_INTEGRATION_API_KEY)
    yield
    set_api_key(_INTEGRATION_API_KEY)


# ---------------------------------------------------------------------------
# GET /health
# ---------------------------------------------------------------------------

class TestIntegrationHealth:
    def test_health_200(self, http):
        resp = http.get("/health")
        assert resp.status_code == 200

    def test_health_json_body(self, http):
        data = http.get("/health").json()
        assert data["status"] == "healthy"
        assert "timestamp" in data
        assert "uptime_seconds" in data

    def test_health_has_x_request_id(self, http):
        resp = http.get("/health")
        assert "x-request-id" in resp.headers


# ---------------------------------------------------------------------------
# GET /ready
# ---------------------------------------------------------------------------

class TestIntegrationReady:
    def test_ready_200(self, http):
        resp = http.get("/ready")
        assert resp.status_code == 200

    def test_ready_has_checks(self, http):
        data = http.get("/ready").json()
        assert "checks" in data


# ---------------------------------------------------------------------------
# GET /metrics
# ---------------------------------------------------------------------------

class TestIntegrationMetrics:
    def test_metrics_200(self, http):
        resp = http.get("/metrics")
        assert resp.status_code == 200

    def test_metrics_content_type_plain(self, http):
        resp = http.get("/metrics")
        assert "text/plain" in resp.headers["content-type"]


# ---------------------------------------------------------------------------
# GET /metrics/json
# ---------------------------------------------------------------------------

class TestIntegrationMetricsJson:
    def test_metrics_json_200(self, http):
        resp = http.get("/metrics/json")
        assert resp.status_code == 200

    def test_metrics_json_structure(self, http):
        data = http.get("/metrics/json").json()
        assert "metadata" in data
        assert "counters" in data
        assert "gauges" in data
        assert "histograms" in data

    def test_metrics_json_content_type(self, http):
        resp = http.get("/metrics/json")
        assert "application/json" in resp.headers["content-type"]


# ---------------------------------------------------------------------------
# GET /status
# ---------------------------------------------------------------------------

class TestIntegrationStatus:
    def test_status_200(self, http):
        resp = http.get("/status")
        assert resp.status_code == 200

    def test_status_structure(self, http):
        data = http.get("/status").json()
        assert "timestamp" in data
        assert "scheduler" in data
        assert "collectors" in data


# ---------------------------------------------------------------------------
# GET /collectors  &  POST /collectors/{name}/run
# ---------------------------------------------------------------------------

class TestIntegrationCollectors:
    def test_collectors_empty(self, http):
        data = http.get("/collectors").json()
        assert data == []

    def test_collectors_registered(self, http):
        from unittest.mock import MagicMock
        mock_cls = MagicMock()
        mock_cls.__name__ = "MockCollector"
        register_collector(
            "live_mock",
            mock_cls,
            last_run={"status": "success", "timestamp": "2024-01-01T00:00:00Z", "count": 3},
        )
        data = http.get("/collectors").json()
        assert len(data) == 1
        assert data[0]["name"] == "live_mock"

    def test_run_unknown_collector_404(self, http):
        resp = http.post("/collectors/nope/run")
        assert resp.status_code == 404

    def test_run_collector_success(self, http):
        from unittest.mock import MagicMock
        result_mock = MagicMock()
        result_mock.status = "success"
        result_mock.count = 7

        instance_mock = MagicMock()
        instance_mock.run.return_value = result_mock

        cls_mock = MagicMock(return_value=instance_mock)
        register_collector("live_runner", cls_mock)

        resp = http.post("/collectors/live_runner/run")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "success"
        assert data["items_collected"] == 7


# ---------------------------------------------------------------------------
# GET /dlq  &  POST /dlq/{id}/retry  &  DELETE /dlq
# ---------------------------------------------------------------------------

class TestIntegrationDLQ:
    def test_dlq_empty(self, http):
        data = http.get("/dlq").json()
        assert data["items"] == []

    def test_dlq_populated(self, http):
        dlq = InMemoryDLQ()
        dlq.send(data={"u": "x"}, reason="Err", error_type="E", source="rss")
        set_dlq(dlq)

        data = http.get("/dlq").json()
        assert len(data["items"]) == 1
        assert data["stats"]["total_items"] == 1

    def test_dlq_retry_item(self, http):
        dlq = InMemoryDLQ()
        item_id = dlq.send(data={"u": "x"}, reason="Err", error_type="E")
        set_dlq(dlq)

        resp = http.post(f"/dlq/{item_id}/retry")
        assert resp.status_code == 200
        assert resp.json()["status"] == "retried"

    def test_dlq_clear(self, http):
        dlq = InMemoryDLQ()
        dlq.send(data={}, reason="R", error_type="E")
        dlq.send(data={}, reason="R2", error_type="E")
        set_dlq(dlq)

        resp = http.delete("/dlq")
        assert resp.status_code == 200
        assert resp.json()["cleared"] == 2

        assert http.get("/dlq").json()["items"] == []


# ---------------------------------------------------------------------------
# API key authentication (live server)
# ---------------------------------------------------------------------------

class TestIntegrationAPIKeyAuth:
    def test_auth_enforced_without_key_header(self, live_server):
        """Auth is always on — requests without the key header return 401."""
        with httpx.Client(base_url=live_server, timeout=10.0) as c:
            resp = c.get("/status")
        assert resp.status_code == 401

    def test_with_key_401_wrong_header(self, live_server):
        with httpx.Client(base_url=live_server, timeout=10.0) as c:
            resp = c.get("/status", headers={"X-API-Key": "wrong-key"})
        assert resp.status_code == 401

    def test_with_key_200_correct_header(self, live_server):
        with httpx.Client(base_url=live_server, timeout=10.0) as c:
            resp = c.get("/status", headers={"X-API-Key": _INTEGRATION_API_KEY})
        assert resp.status_code == 200

    def test_health_bypasses_key(self, live_server):
        with httpx.Client(base_url=live_server, timeout=10.0) as c:
            resp = c.get("/health")
        assert resp.status_code == 200


# ---------------------------------------------------------------------------
# OpenAPI docs (live server)
# ---------------------------------------------------------------------------

class TestIntegrationOpenAPI:
    def test_docs_endpoint_200(self, http):
        resp = http.get("/docs")
        assert resp.status_code == 200

    def test_openapi_schema_title(self, http):
        schema = http.get("/openapi.json").json()
        assert "Information Bot" in schema["info"]["title"]

    def test_openapi_schema_version(self, http):
        schema = http.get("/openapi.json").json()
        assert "version" in schema["info"]


# ---------------------------------------------------------------------------
# Request ID header (live server)
# ---------------------------------------------------------------------------

class TestIntegrationRequestID:
    def test_request_id_present(self, http):
        resp = http.get("/health")
        assert "x-request-id" in resp.headers

    def test_request_id_unique_per_request(self, http):
        id1 = http.get("/health").headers["x-request-id"]
        id2 = http.get("/health").headers["x-request-id"]
        assert id1 != id2

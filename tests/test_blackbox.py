"""
Blackbox integration tests for information-bot HTTP API.

Starts the real server as a subprocess, tests it purely via HTTP.
No imports from any application module.
"""

import socket
import subprocess
import sys
import time
import os

import pytest
import requests


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_for_server(base_url: str, timeout: float = 10.0) -> None:
    deadline = time.time() + timeout
    last_exc = None
    while time.time() < deadline:
        try:
            r = requests.get(f"{base_url}/health", timeout=1)
            if r.status_code == 200:
                return
        except Exception as exc:
            last_exc = exc
        time.sleep(0.3)
    raise RuntimeError(
        f"Server at {base_url} did not become ready within {timeout}s. "
        f"Last error: {last_exc}"
    )


def _start_server(port: int, env: dict = None) -> subprocess.Popen:
    """Launch uvicorn serving the FastAPI app on the given port."""
    proc_env = os.environ.copy()
    proc_env["API_PORT"] = str(port)
    if env:
        proc_env.update(env)

    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "api.server:create_app",
            "--factory",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        env=proc_env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return proc


# ---------------------------------------------------------------------------
# Session-scoped server fixture (no auth)
# ---------------------------------------------------------------------------

@pytest.fixture(scope="session")
def server_url():
    port = _find_free_port()
    proc = _start_server(port)
    base_url = f"http://127.0.0.1:{port}"
    try:
        _wait_for_server(base_url)
        yield base_url
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


# ---------------------------------------------------------------------------
# Session-scoped server fixture (with API key auth)
# ---------------------------------------------------------------------------

_TEST_API_KEY = "test-secret-key"


@pytest.fixture(scope="session")
def auth_server_url():
    port = _find_free_port()
    proc = _start_server(port, env={"API_KEY": _TEST_API_KEY})
    base_url = f"http://127.0.0.1:{port}"
    try:
        _wait_for_server(base_url)
        yield base_url
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


# ---------------------------------------------------------------------------
# /health
# ---------------------------------------------------------------------------

@pytest.mark.blackbox
def test_health_returns_200(server_url):
    r = requests.get(f"{server_url}/health")
    assert r.status_code == 200


@pytest.mark.blackbox
def test_health_returns_json_with_status_field(server_url):
    r = requests.get(f"{server_url}/health")
    assert r.status_code == 200
    body = r.json()
    assert "status" in body


@pytest.mark.blackbox
def test_health_content_type_is_json(server_url):
    r = requests.get(f"{server_url}/health")
    assert "application/json" in r.headers.get("Content-Type", "")


# ---------------------------------------------------------------------------
# /ready
# ---------------------------------------------------------------------------

@pytest.mark.blackbox
def test_ready_responds(server_url):
    r = requests.get(f"{server_url}/ready")
    assert r.status_code in (200, 503)


@pytest.mark.blackbox
def test_ready_returns_json(server_url):
    r = requests.get(f"{server_url}/ready")
    assert r.status_code in (200, 503)
    body = r.json()
    assert isinstance(body, dict)


# ---------------------------------------------------------------------------
# /metrics
# ---------------------------------------------------------------------------

@pytest.mark.blackbox
def test_metrics_returns_200(server_url):
    r = requests.get(f"{server_url}/metrics")
    assert r.status_code == 200


@pytest.mark.blackbox
def test_metrics_content_type_is_text_plain(server_url):
    r = requests.get(f"{server_url}/metrics")
    assert "text/plain" in r.headers.get("Content-Type", "")


@pytest.mark.blackbox
def test_metrics_body_is_prometheus_format_or_empty(server_url):
    r = requests.get(f"{server_url}/metrics")
    text = r.text
    if not text.strip():
        return
    lines = text.splitlines()
    assert any(
        line.startswith("#") or (line and not line.startswith(" ") and " " in line)
        for line in lines
    ), f"Metrics body is non-empty but has no Prometheus-format lines: {text[:300]}"


# ---------------------------------------------------------------------------
# /metrics/json
# ---------------------------------------------------------------------------

@pytest.mark.blackbox
def test_metrics_json_returns_200(server_url):
    r = requests.get(f"{server_url}/metrics/json")
    assert r.status_code == 200


@pytest.mark.blackbox
def test_metrics_json_has_required_keys(server_url):
    r = requests.get(f"{server_url}/metrics/json")
    body = r.json()
    assert "counters" in body
    assert "gauges" in body
    assert "histograms" in body


# ---------------------------------------------------------------------------
# /status
# ---------------------------------------------------------------------------

@pytest.mark.blackbox
def test_status_returns_200(server_url):
    r = requests.get(f"{server_url}/status")
    assert r.status_code == 200


@pytest.mark.blackbox
def test_status_returns_json(server_url):
    r = requests.get(f"{server_url}/status")
    body = r.json()
    assert isinstance(body, dict)


# ---------------------------------------------------------------------------
# /collectors
# ---------------------------------------------------------------------------

@pytest.mark.blackbox
def test_collectors_returns_200(server_url):
    r = requests.get(f"{server_url}/collectors")
    assert r.status_code == 200


@pytest.mark.blackbox
def test_collectors_returns_json(server_url):
    r = requests.get(f"{server_url}/collectors")
    body = r.json()
    assert isinstance(body, (list, dict))


# ---------------------------------------------------------------------------
# POST /collectors/{name}/run
# ---------------------------------------------------------------------------

@pytest.mark.blackbox
def test_run_valid_collector_hn_returns_200_or_202(server_url):
    r = requests.post(f"{server_url}/collectors/hn/run")
    assert r.status_code in (200, 202, 404), (
        f"Expected 200, 202, or 404 (not registered), got {r.status_code}"
    )


@pytest.mark.blackbox
def test_run_collector_with_path_traversal_returns_422_or_400(server_url):
    r = requests.post(f"{server_url}/collectors/../../etc/run")
    assert r.status_code in (400, 404, 422), (
        f"Expected 400/404/422 for path traversal, got {r.status_code}"
    )


@pytest.mark.blackbox
def test_run_collector_with_shell_metacharacters_returns_422_or_400(server_url):
    r = requests.post(f"{server_url}/collectors/foo;bar/run")
    assert r.status_code in (400, 404, 422), (
        f"Expected 400/404/422 for shell metacharacters, got {r.status_code}"
    )


@pytest.mark.blackbox
def test_run_collector_with_dollar_sign_returns_422_or_400(server_url):
    r = requests.post(f"{server_url}/collectors/$PATH/run")
    assert r.status_code in (400, 404, 422), (
        f"Expected 400/404/422 for shell metacharacter '$', got {r.status_code}"
    )


@pytest.mark.blackbox
def test_run_collector_rate_limiting_returns_429_after_excess_requests(server_url):
    responses = [
        requests.post(f"{server_url}/collectors/hn/run", timeout=5)
        for _ in range(12)
    ]
    status_codes = [r.status_code for r in responses]
    assert 429 in status_codes, (
        f"Expected a 429 after >10 rapid POST requests, got: {status_codes}"
    )


# ---------------------------------------------------------------------------
# /dlq
# ---------------------------------------------------------------------------

@pytest.mark.blackbox
def test_dlq_get_returns_200(server_url):
    r = requests.get(f"{server_url}/dlq")
    assert r.status_code == 200


@pytest.mark.blackbox
def test_dlq_get_returns_json(server_url):
    r = requests.get(f"{server_url}/dlq")
    body = r.json()
    assert isinstance(body, dict)


@pytest.mark.blackbox
def test_dlq_delete_returns_200(server_url):
    r = requests.delete(f"{server_url}/dlq")
    assert r.status_code == 200


@pytest.mark.blackbox
def test_dlq_retry_nonexistent_id_returns_404_or_422(server_url):
    r = requests.post(f"{server_url}/dlq/nonexistent-id-12345/retry")
    assert r.status_code in (404, 422, 429), (
        f"Expected 404, 422, or 429 (rate limited) for nonexistent DLQ item, got {r.status_code}"
    )


# ---------------------------------------------------------------------------
# /docs
# ---------------------------------------------------------------------------

@pytest.mark.blackbox
def test_docs_returns_200(server_url):
    r = requests.get(f"{server_url}/docs")
    assert r.status_code == 200


@pytest.mark.blackbox
def test_docs_content_type_is_html(server_url):
    r = requests.get(f"{server_url}/docs")
    assert "text/html" in r.headers.get("Content-Type", "")


# ---------------------------------------------------------------------------
# Auth tests (second server with API_KEY set)
# ---------------------------------------------------------------------------

@pytest.mark.blackbox
def test_auth_request_without_key_returns_401_or_403(auth_server_url):
    r = requests.get(f"{auth_server_url}/status")
    assert r.status_code in (401, 403), (
        f"Expected 401 or 403 without API key, got {r.status_code}"
    )


@pytest.mark.blackbox
def test_auth_request_with_correct_key_returns_200(auth_server_url):
    r = requests.get(
        f"{auth_server_url}/status",
        headers={"X-API-Key": _TEST_API_KEY},
    )
    assert r.status_code == 200


@pytest.mark.blackbox
def test_auth_request_with_wrong_key_returns_401_or_403(auth_server_url):
    r = requests.get(
        f"{auth_server_url}/status",
        headers={"X-API-Key": "wrong-key"},
    )
    assert r.status_code in (401, 403)


@pytest.mark.blackbox
def test_auth_health_always_returns_200_without_key(auth_server_url):
    r = requests.get(f"{auth_server_url}/health")
    assert r.status_code == 200


@pytest.mark.blackbox
def test_auth_ready_always_responds_without_key(auth_server_url):
    r = requests.get(f"{auth_server_url}/ready")
    assert r.status_code in (200, 503)

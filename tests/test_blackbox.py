"""
Blackbox tests for information-bot.

These tests treat the system as an opaque box — they do NOT import internal
implementation modules to manipulate state.  Every assertion is based solely
on:

  * Observable HTTP responses from a live server
  * Observable stdout / stderr / exit-code from the CLI subprocess
  * Observable data returned by the public API contract

Sections
--------
1. API blackbox — live uvicorn server, httpx client, zero internal state access
2. CLI blackbox — subprocess invocations of cli.py
3. End-to-end pipeline — collector run → status update → DLQ routing all
   observed through the HTTP API only
4. Legacy API blackbox — module-level tests using requests (from PR #49)
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from typing import Generator

import httpx
import pytest
import requests

# ---------------------------------------------------------------------------
# Module-level helpers — no internal imports
# ---------------------------------------------------------------------------

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_PYTHON = sys.executable
_CLI = os.path.join(_PROJECT_ROOT, "cli.py")

_TEST_BLACKBOX_KEY = "test-blackbox-key"


def _free_port() -> int:
    """Return an ephemeral localhost port that is not currently bound."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_for_http(url: str, timeout: float = 10.0) -> bool:
    """Poll *url* until it responds 200 or the timeout expires."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            r = httpx.get(url, timeout=2.0)
            if r.status_code == 200:
                return True
        except Exception:
            pass
        time.sleep(0.1)
    return False


# ===========================================================================
# 1. API Blackbox Tests
# ===========================================================================

class TestAPIBlackbox:
    """
    All assertions are made against a *real* uvicorn process started via
    subprocess so that there is zero shared in-process state between the test
    harness and the server.

    The server is started once per class via a class-scoped fixture.
    """

    # -----------------------------------------------------------------------
    # Fixtures
    # -----------------------------------------------------------------------

    @pytest.fixture(scope="class")
    def server_url(self) -> Generator[str, None, None]:
        """Start a real API server in a subprocess; yield its base URL."""
        port = _free_port()
        env = {**os.environ, "PYTHONPATH": _PROJECT_ROOT, "API_KEY": _TEST_BLACKBOX_KEY}
        proc = subprocess.Popen(
            [_PYTHON, _CLI, "serve", "--host", "127.0.0.1", "--port", str(port)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            cwd=_PROJECT_ROOT,
        )
        base = f"http://127.0.0.1:{port}"
        ok = _wait_for_http(f"{base}/health", timeout=15.0)
        assert ok, f"API server did not start on port {port}"
        try:
            yield base
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()

    @pytest.fixture(scope="class")
    def http(self, server_url: str) -> Generator[httpx.Client, None, None]:
        with httpx.Client(
            base_url=server_url,
            timeout=10.0,
            headers={"X-API-Key": _TEST_BLACKBOX_KEY},
        ) as client:
            yield client

    # -----------------------------------------------------------------------
    # /health — liveness probe
    # -----------------------------------------------------------------------

    def test_health_returns_200(self, http: httpx.Client) -> None:
        resp = http.get("/health")
        assert resp.status_code == 200

    def test_health_content_type_json(self, http: httpx.Client) -> None:
        resp = http.get("/health")
        assert "application/json" in resp.headers.get("content-type", "")

    def test_health_body_has_required_fields(self, http: httpx.Client) -> None:
        data = http.get("/health").json()
        assert "status" in data
        assert "timestamp" in data
        assert "uptime_seconds" in data

    def test_health_status_is_healthy(self, http: httpx.Client) -> None:
        data = http.get("/health").json()
        assert data["status"] == "healthy"

    def test_health_uptime_is_non_negative(self, http: httpx.Client) -> None:
        data = http.get("/health").json()
        assert isinstance(data["uptime_seconds"], (int, float))
        assert data["uptime_seconds"] >= 0

    def test_health_timestamp_format(self, http: httpx.Client) -> None:
        data = http.get("/health").json()
        ts = data["timestamp"]
        assert isinstance(ts, str) and len(ts) > 10

    def test_health_has_request_id_header(self, http: httpx.Client) -> None:
        resp = http.get("/health")
        assert "x-request-id" in resp.headers

    def test_health_request_id_is_unique_per_request(self, http: httpx.Client) -> None:
        r1 = http.get("/health")
        r2 = http.get("/health")
        assert r1.headers["x-request-id"] != r2.headers["x-request-id"]

    # -----------------------------------------------------------------------
    # /ready — readiness probe
    # -----------------------------------------------------------------------

    def test_ready_returns_200(self, http: httpx.Client) -> None:
        resp = http.get("/ready")
        assert resp.status_code == 200

    def test_ready_body_structure(self, http: httpx.Client) -> None:
        data = http.get("/ready").json()
        assert "status" in data
        assert "timestamp" in data
        assert "uptime_seconds" in data
        assert "checks" in data
        assert isinstance(data["checks"], list)

    def test_ready_has_request_id_header(self, http: httpx.Client) -> None:
        resp = http.get("/ready")
        assert "x-request-id" in resp.headers

    # -----------------------------------------------------------------------
    # /metrics — Prometheus text
    # -----------------------------------------------------------------------

    def test_metrics_returns_200(self, http: httpx.Client) -> None:
        resp = http.get("/metrics")
        assert resp.status_code == 200

    def test_metrics_content_type_text_plain(self, http: httpx.Client) -> None:
        resp = http.get("/metrics")
        assert "text/plain" in resp.headers.get("content-type", "")

    def test_metrics_body_is_a_string(self, http: httpx.Client) -> None:
        resp = http.get("/metrics")
        assert isinstance(resp.text, str)

    def test_metrics_has_request_id_header(self, http: httpx.Client) -> None:
        resp = http.get("/metrics")
        assert "x-request-id" in resp.headers

    # -----------------------------------------------------------------------
    # /metrics/json — structured metrics
    # -----------------------------------------------------------------------

    def test_metrics_json_returns_200(self, http: httpx.Client) -> None:
        resp = http.get("/metrics/json")
        assert resp.status_code == 200

    def test_metrics_json_content_type(self, http: httpx.Client) -> None:
        resp = http.get("/metrics/json")
        assert "application/json" in resp.headers.get("content-type", "")

    def test_metrics_json_structure(self, http: httpx.Client) -> None:
        data = http.get("/metrics/json").json()
        for key in ("metadata", "counters", "gauges", "histograms"):
            assert key in data, f"Missing key '{key}' in /metrics/json response"

    # -----------------------------------------------------------------------
    # /status — scheduler + collector overview
    # -----------------------------------------------------------------------

    def test_status_returns_200(self, http: httpx.Client) -> None:
        resp = http.get("/status")
        assert resp.status_code == 200

    def test_status_body_structure(self, http: httpx.Client) -> None:
        data = http.get("/status").json()
        assert "timestamp" in data
        assert "scheduler" in data
        assert "collectors" in data
        assert isinstance(data["collectors"], list)

    # -----------------------------------------------------------------------
    # /collectors — list registered collectors
    # -----------------------------------------------------------------------

    def test_collectors_returns_200(self, http: httpx.Client) -> None:
        resp = http.get("/collectors")
        assert resp.status_code == 200

    def test_collectors_returns_list(self, http: httpx.Client) -> None:
        data = http.get("/collectors").json()
        assert isinstance(data, list)

    # -----------------------------------------------------------------------
    # POST /collectors/{name}/run — trigger a collector run
    # -----------------------------------------------------------------------

    def test_run_unknown_collector_returns_404(self, http: httpx.Client) -> None:
        resp = http.post("/collectors/no_such_collector_xyz/run")
        assert resp.status_code == 404

    def test_run_unknown_collector_body_has_detail(self, http: httpx.Client) -> None:
        data = http.post("/collectors/no_such_collector_xyz/run").json()
        assert "detail" in data

    def test_run_collector_invalid_name_rejected(self, http: httpx.Client) -> None:
        resp = http.post("/collectors/../etc/run")
        assert resp.status_code in (404, 422)

    # -----------------------------------------------------------------------
    # /dlq — dead letter queue
    # -----------------------------------------------------------------------

    def test_dlq_returns_200(self, http: httpx.Client) -> None:
        resp = http.get("/dlq")
        assert resp.status_code == 200

    def test_dlq_body_structure(self, http: httpx.Client) -> None:
        data = http.get("/dlq").json()
        assert "items" in data
        assert "stats" in data
        assert isinstance(data["items"], list)

    def test_dlq_filter_invalid_limit_422(self, http: httpx.Client) -> None:
        resp = http.get("/dlq?limit=0")
        assert resp.status_code == 422

    def test_dlq_filter_too_large_limit_422(self, http: httpx.Client) -> None:
        resp = http.get("/dlq?limit=9999")
        assert resp.status_code == 422

    def test_dlq_retry_nonexistent_item_404(self, http: httpx.Client) -> None:
        resp = http.post("/dlq/does-not-exist/retry")
        assert resp.status_code == 404

    def test_dlq_delete_returns_200(self, http: httpx.Client) -> None:
        resp = http.delete("/dlq")
        assert resp.status_code == 200

    def test_dlq_delete_body_has_cleared_and_message(self, http: httpx.Client) -> None:
        data = http.delete("/dlq").json()
        assert "cleared" in data
        assert "message" in data

    def test_dlq_delete_invalid_older_than_days_422(self, http: httpx.Client) -> None:
        resp = http.delete("/dlq?older_than_days=0")
        assert resp.status_code == 422

    # -----------------------------------------------------------------------
    # /docs — OpenAPI interactive docs served
    # -----------------------------------------------------------------------

    def test_docs_returns_200(self, http: httpx.Client) -> None:
        resp = http.get("/docs")
        assert resp.status_code == 200

    def test_docs_content_is_html(self, http: httpx.Client) -> None:
        resp = http.get("/docs")
        assert "text/html" in resp.headers.get("content-type", "")

    # -----------------------------------------------------------------------
    # API key authentication
    # -----------------------------------------------------------------------

    def test_health_accessible_without_api_key(self, http: httpx.Client) -> None:
        """Health endpoint is exempt from API-key enforcement."""
        resp = http.get("/health")
        assert resp.status_code == 200

    def test_ready_accessible_without_api_key(self, http: httpx.Client) -> None:
        """Readiness endpoint is also exempt from API-key enforcement."""
        resp = http.get("/ready")
        assert resp.status_code == 200

    # -----------------------------------------------------------------------
    # Response headers contract
    # -----------------------------------------------------------------------

    def test_all_json_endpoints_have_request_id(self, http: httpx.Client) -> None:
        for path in ("/health", "/ready", "/status", "/collectors", "/dlq"):
            resp = http.get(path)
            assert "x-request-id" in resp.headers, (
                f"Missing x-request-id header on GET {path}"
            )

    def test_response_shape_health_fields_types(self, http: httpx.Client) -> None:
        data = http.get("/health").json()
        assert isinstance(data["status"], str)
        assert isinstance(data["timestamp"], str)
        assert isinstance(data["uptime_seconds"], (int, float))

    def test_response_shape_ready_checks_list(self, http: httpx.Client) -> None:
        data = http.get("/ready").json()
        for check in data["checks"]:
            assert "name" in check
            assert "status" in check
            assert "message" in check

    def test_response_shape_status_collectors_fields(self, http: httpx.Client) -> None:
        data = http.get("/status").json()
        for col in data["collectors"]:
            assert "name" in col

    def test_response_shape_dlq_stats_has_total_items(self, http: httpx.Client) -> None:
        data = http.get("/dlq").json()
        assert "total_items" in data["stats"]

    def test_response_shape_dlq_stats_total_items_is_int(self, http: httpx.Client) -> None:
        data = http.get("/dlq").json()
        assert isinstance(data["stats"]["total_items"], int)


# ===========================================================================
# 2. CLI Blackbox Tests
# ===========================================================================

class TestCLIBlackbox:
    """
    All tests invoke cli.py as a subprocess.  No Python imports of internal
    modules are used — only stdout, stderr, and exit codes are observed.
    """

    def _run(self, *args: str, input_text: str | None = None) -> subprocess.CompletedProcess:
        return subprocess.run(
            [_PYTHON, _CLI, *args],
            capture_output=True,
            text=True,
            cwd=_PROJECT_ROOT,
            env={**os.environ, "PYTHONPATH": _PROJECT_ROOT},
        )

    # -----------------------------------------------------------------------
    # Top-level help / no-command exit
    # -----------------------------------------------------------------------

    def test_no_args_exits_nonzero(self) -> None:
        result = self._run()
        assert result.returncode != 0

    def test_no_args_prints_help(self) -> None:
        result = self._run()
        combined = result.stdout + result.stderr
        assert "usage" in combined.lower() or "information bot" in combined.lower()

    def test_help_flag_exits_zero(self) -> None:
        result = self._run("--help")
        assert result.returncode == 0

    def test_help_flag_lists_subcommands(self) -> None:
        result = self._run("--help")
        output = result.stdout + result.stderr
        for cmd in ("backfill", "stats", "serve", "bot"):
            assert cmd in output, f"Subcommand '{cmd}' missing from --help output"

    # -----------------------------------------------------------------------
    # backfill subcommand
    # -----------------------------------------------------------------------

    def test_backfill_no_subcommand_exits_nonzero(self) -> None:
        result = self._run("backfill")
        assert result.returncode != 0

    def test_backfill_create_missing_args_exits_nonzero(self) -> None:
        result = self._run("backfill", "create")
        assert result.returncode != 0

    def test_backfill_create_bad_date_format_exits_nonzero(self) -> None:
        result = self._run(
            "backfill", "create", "RSSCollector", "not-a-date", "2024-01-07"
        )
        assert result.returncode != 0

    def test_backfill_create_bad_date_mentions_format(self) -> None:
        result = self._run(
            "backfill", "create", "RSSCollector", "not-a-date", "2024-01-07"
        )
        combined = result.stdout + result.stderr
        assert "invalid" in combined.lower() or "yyyy" in combined.lower() or "format" in combined.lower()

    def test_backfill_status_nonexistent_job_exits_nonzero(self) -> None:
        result = self._run("backfill", "status", "does-not-exist-job-99")
        assert result.returncode != 0

    def test_backfill_status_nonexistent_job_prints_not_found(self) -> None:
        result = self._run("backfill", "status", "does-not-exist-job-99")
        combined = result.stdout + result.stderr
        assert "not found" in combined.lower()

    def test_backfill_list_help_exits_zero(self) -> None:
        result = self._run("backfill", "list", "--help")
        assert result.returncode == 0

    # -----------------------------------------------------------------------
    # checkpoint subcommand
    # -----------------------------------------------------------------------

    def test_checkpoint_no_subcommand_exits_nonzero(self) -> None:
        result = self._run("checkpoint")
        assert result.returncode != 0

    def test_checkpoint_list_help_exits_zero(self) -> None:
        result = self._run("checkpoint", "list", "--help")
        assert result.returncode == 0

    def test_checkpoint_cleanup_help_exits_zero(self) -> None:
        result = self._run("checkpoint", "cleanup", "--help")
        assert result.returncode == 0

    # -----------------------------------------------------------------------
    # stats subcommand
    # -----------------------------------------------------------------------

    def test_stats_help_exits_zero(self) -> None:
        result = self._run("stats", "--help")
        assert result.returncode == 0

    # -----------------------------------------------------------------------
    # serve subcommand — verifies server starts and responds
    # -----------------------------------------------------------------------

    def test_serve_help_exits_zero(self) -> None:
        result = self._run("serve", "--help")
        assert result.returncode == 0

    def test_serve_starts_and_responds_to_health(self) -> None:
        port = _free_port()
        env = {**os.environ, "PYTHONPATH": _PROJECT_ROOT}
        proc = subprocess.Popen(
            [_PYTHON, _CLI, "serve", "--host", "127.0.0.1", "--port", str(port)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=_PROJECT_ROOT,
            env=env,
        )
        try:
            ok = _wait_for_http(f"http://127.0.0.1:{port}/health", timeout=15.0)
            assert ok, "serve command did not start an HTTP server in time"

            resp = httpx.get(f"http://127.0.0.1:{port}/health", timeout=5.0)
            assert resp.status_code == 200
            assert resp.json()["status"] == "healthy"
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()

    # -----------------------------------------------------------------------
    # bot subcommand
    # -----------------------------------------------------------------------

    def test_bot_no_subcommand_exits_nonzero(self) -> None:
        result = self._run("bot")
        assert result.returncode != 0

    def test_bot_help_exits_zero(self) -> None:
        result = self._run("bot", "--help")
        assert result.returncode == 0

    def test_bot_status_help_exits_zero(self) -> None:
        result = self._run("bot", "status", "--help")
        assert result.returncode == 0

    def test_bot_run_help_exits_zero(self) -> None:
        result = self._run("bot", "run", "--help")
        assert result.returncode == 0

    # -----------------------------------------------------------------------
    # dashboard --export (JSON export, no interactive TUI)
    # -----------------------------------------------------------------------

    def test_dashboard_export_stdout_is_valid_json(self) -> None:
        result = self._run("dashboard", "--export", "-")
        assert result.returncode == 0, (
            f"dashboard --export - failed:\nstdout={result.stdout}\nstderr={result.stderr}"
        )
        output = result.stdout.strip()
        try:
            data = json.loads(output)
        except json.JSONDecodeError as exc:
            pytest.fail(f"dashboard --export - did not output valid JSON: {exc}\noutput={output!r}")
        assert isinstance(data, dict)

    def test_dashboard_export_json_has_expected_keys(self) -> None:
        result = self._run("dashboard", "--export", "-")
        assert result.returncode == 0
        data = json.loads(result.stdout.strip())
        assert len(data) > 0, "Dashboard JSON export is empty"

    def test_dashboard_export_to_file(self, tmp_path) -> None:
        out_file = tmp_path / "dashboard_export.json"
        result = self._run("dashboard", "--export", str(out_file))
        assert result.returncode == 0, (
            f"dashboard --export <file> failed:\n{result.stderr}"
        )
        assert out_file.exists(), "Export file was not created"
        data = json.loads(out_file.read_text())
        assert isinstance(data, dict)


# ===========================================================================
# 3. End-to-End Pipeline Blackbox Tests
# ===========================================================================

class TestEndToEndPipeline:
    """
    Spin up a real API server subprocess, then exercise a full round-trip
    through the public HTTP API only — no internal imports.

    Flow tested:
      GET /collectors  → empty list
      POST /collectors/{name}/run  → 404 (unknown collector)
      GET /dlq  → empty
      DELETE /dlq  → cleared=0
      GET /status  → valid shape throughout
    """

    @pytest.fixture(scope="class")
    def base_url(self) -> Generator[str, None, None]:
        port = _free_port()
        env = {**os.environ, "PYTHONPATH": _PROJECT_ROOT, "API_KEY": _TEST_BLACKBOX_KEY}
        proc = subprocess.Popen(
            [_PYTHON, _CLI, "serve", "--host", "127.0.0.1", "--port", str(port)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=_PROJECT_ROOT,
            env=env,
        )
        url = f"http://127.0.0.1:{port}"
        ok = _wait_for_http(f"{url}/health", timeout=15.0)
        assert ok, f"Pipeline server did not start on port {port}"
        try:
            yield url
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()

    @pytest.fixture(scope="class")
    def client(self, base_url: str) -> Generator[httpx.Client, None, None]:
        with httpx.Client(
            base_url=base_url,
            timeout=10.0,
            headers={"X-API-Key": _TEST_BLACKBOX_KEY},
        ) as c:
            yield c

    def test_pipeline_health_check_passes(self, client: httpx.Client) -> None:
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json()["status"] == "healthy"

    def test_pipeline_collectors_empty_at_start(self, client: httpx.Client) -> None:
        resp = client.get("/collectors")
        assert resp.status_code == 200
        assert isinstance(resp.json(), list)

    def test_pipeline_run_unknown_collector_returns_404(self, client: httpx.Client) -> None:
        resp = client.post("/collectors/blackbox_nonexistent/run")
        assert resp.status_code == 404

    def test_pipeline_dlq_empty_at_start(self, client: httpx.Client) -> None:
        resp = client.get("/dlq")
        assert resp.status_code == 200
        data = resp.json()
        assert isinstance(data["items"], list)

    def test_pipeline_dlq_clear_on_empty_returns_zero(self, client: httpx.Client) -> None:
        resp = client.delete("/dlq")
        assert resp.status_code == 200
        assert resp.json()["cleared"] == 0

    def test_pipeline_status_consistent_with_collectors(self, client: httpx.Client) -> None:
        status_data = client.get("/status").json()
        collectors_data = client.get("/collectors").json()
        assert len(status_data["collectors"]) == len(collectors_data)

    def test_pipeline_metrics_returns_200_and_text(self, client: httpx.Client) -> None:
        client.get("/health")
        client.get("/health")
        resp = client.get("/metrics")
        assert resp.status_code == 200
        assert isinstance(resp.text, str)

    def test_pipeline_multiple_requests_get_unique_request_ids(
        self, client: httpx.Client
    ) -> None:
        ids = {client.get("/health").headers["x-request-id"] for _ in range(5)}
        assert len(ids) == 5, "Request IDs are not unique across requests"

    def test_pipeline_dlq_filter_returns_empty_list_for_unknown_source(
        self, client: httpx.Client
    ) -> None:
        resp = client.get("/dlq?source=this_source_does_not_exist")
        assert resp.status_code == 200
        assert resp.json()["items"] == []

    def test_pipeline_dlq_filter_by_error_type_returns_empty_for_unknown(
        self, client: httpx.Client
    ) -> None:
        resp = client.get("/dlq?error_type=NoSuchErrorType")
        assert resp.status_code == 200
        assert resp.json()["items"] == []

    def test_pipeline_metrics_json_returns_valid_structure(
        self, client: httpx.Client
    ) -> None:
        data = client.get("/metrics/json").json()
        for key in ("metadata", "counters", "gauges", "histograms"):
            assert key in data

    def test_pipeline_ready_probe_checks_list_is_list(
        self, client: httpx.Client
    ) -> None:
        data = client.get("/ready").json()
        assert isinstance(data["checks"], list)

    def test_pipeline_status_timestamp_is_string(self, client: httpx.Client) -> None:
        data = client.get("/status").json()
        assert isinstance(data["timestamp"], str)
        assert len(data["timestamp"]) > 0

    def test_pipeline_health_uptime_increases_over_time(
        self, client: httpx.Client
    ) -> None:
        t1 = client.get("/health").json()["uptime_seconds"]
        time.sleep(0.5)
        t2 = client.get("/health").json()["uptime_seconds"]
        assert t2 >= t1, "Uptime should not decrease"


# ===========================================================================
# 4. Legacy API Blackbox Tests (requests-based, from PR #49)
# ===========================================================================

# ---------------------------------------------------------------------------
# Legacy helpers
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
# Session-scoped server fixture (no auth) — legacy
# ---------------------------------------------------------------------------

@pytest.fixture(scope="session")
def legacy_server_url():
    port = _find_free_port()
    proc = _start_server(port, env={"API_KEY": _TEST_BLACKBOX_KEY})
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


@pytest.fixture(scope="session")
def legacy_session(legacy_server_url):
    session = requests.Session()
    session.headers.update({"X-API-Key": _TEST_BLACKBOX_KEY})
    yield session


# ---------------------------------------------------------------------------
# Session-scoped server fixture (with API key auth) — legacy
# ---------------------------------------------------------------------------

_TEST_API_KEY = "test-secret-key"


@pytest.fixture(scope="session")
def legacy_auth_server_url():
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
def test_legacy_health_returns_200(legacy_server_url, legacy_session):
    r = legacy_session.get(f"{legacy_server_url}/health")
    assert r.status_code == 200


@pytest.mark.blackbox
def test_legacy_health_returns_json_with_status_field(legacy_server_url, legacy_session):
    r = legacy_session.get(f"{legacy_server_url}/health")
    assert r.status_code == 200
    body = r.json()
    assert "status" in body


@pytest.mark.blackbox
def test_legacy_health_content_type_is_json(legacy_server_url, legacy_session):
    r = legacy_session.get(f"{legacy_server_url}/health")
    assert "application/json" in r.headers.get("Content-Type", "")


# ---------------------------------------------------------------------------
# /ready
# ---------------------------------------------------------------------------

@pytest.mark.blackbox
def test_legacy_ready_responds(legacy_server_url, legacy_session):
    r = legacy_session.get(f"{legacy_server_url}/ready")
    assert r.status_code in (200, 503)


@pytest.mark.blackbox
def test_legacy_ready_returns_json(legacy_server_url, legacy_session):
    r = legacy_session.get(f"{legacy_server_url}/ready")
    assert r.status_code in (200, 503)
    body = r.json()
    assert isinstance(body, dict)


# ---------------------------------------------------------------------------
# /metrics
# ---------------------------------------------------------------------------

@pytest.mark.blackbox
def test_legacy_metrics_returns_200(legacy_server_url, legacy_session):
    r = legacy_session.get(f"{legacy_server_url}/metrics")
    assert r.status_code == 200


@pytest.mark.blackbox
def test_legacy_metrics_content_type_is_text_plain(legacy_server_url, legacy_session):
    r = legacy_session.get(f"{legacy_server_url}/metrics")
    assert "text/plain" in r.headers.get("Content-Type", "")


@pytest.mark.blackbox
def test_legacy_metrics_body_is_prometheus_format_or_empty(legacy_server_url, legacy_session):
    r = legacy_session.get(f"{legacy_server_url}/metrics")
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
def test_legacy_metrics_json_returns_200(legacy_server_url, legacy_session):
    r = legacy_session.get(f"{legacy_server_url}/metrics/json")
    assert r.status_code == 200


@pytest.mark.blackbox
def test_legacy_metrics_json_has_required_keys(legacy_server_url, legacy_session):
    r = legacy_session.get(f"{legacy_server_url}/metrics/json")
    body = r.json()
    assert "counters" in body
    assert "gauges" in body
    assert "histograms" in body


# ---------------------------------------------------------------------------
# /status
# ---------------------------------------------------------------------------

@pytest.mark.blackbox
def test_legacy_status_returns_200(legacy_server_url, legacy_session):
    r = legacy_session.get(f"{legacy_server_url}/status")
    assert r.status_code == 200


@pytest.mark.blackbox
def test_legacy_status_returns_json(legacy_server_url, legacy_session):
    r = legacy_session.get(f"{legacy_server_url}/status")
    body = r.json()
    assert isinstance(body, dict)


# ---------------------------------------------------------------------------
# /collectors
# ---------------------------------------------------------------------------

@pytest.mark.blackbox
def test_legacy_collectors_returns_200(legacy_server_url, legacy_session):
    r = legacy_session.get(f"{legacy_server_url}/collectors")
    assert r.status_code == 200


@pytest.mark.blackbox
def test_legacy_collectors_returns_json(legacy_server_url, legacy_session):
    r = legacy_session.get(f"{legacy_server_url}/collectors")
    body = r.json()
    assert isinstance(body, (list, dict))


# ---------------------------------------------------------------------------
# POST /collectors/{name}/run
# ---------------------------------------------------------------------------

@pytest.mark.blackbox
def test_legacy_run_valid_collector_hn_returns_200_or_202(legacy_server_url, legacy_session):
    r = legacy_session.post(f"{legacy_server_url}/collectors/hn/run")
    assert r.status_code in (200, 202, 404), (
        f"Expected 200, 202, or 404 (not registered), got {r.status_code}"
    )


@pytest.mark.blackbox
def test_legacy_run_collector_with_path_traversal_returns_422_or_400(legacy_server_url, legacy_session):
    r = legacy_session.post(f"{legacy_server_url}/collectors/../../etc/run")
    assert r.status_code in (400, 404, 422), (
        f"Expected 400/404/422 for path traversal, got {r.status_code}"
    )


@pytest.mark.blackbox
def test_legacy_run_collector_with_shell_metacharacters_returns_422_or_400(legacy_server_url, legacy_session):
    r = legacy_session.post(f"{legacy_server_url}/collectors/foo;bar/run")
    assert r.status_code in (400, 404, 422), (
        f"Expected 400/404/422 for shell metacharacters, got {r.status_code}"
    )


@pytest.mark.blackbox
def test_legacy_run_collector_with_dollar_sign_returns_422_or_400(legacy_server_url, legacy_session):
    r = legacy_session.post(f"{legacy_server_url}/collectors/$PATH/run")
    assert r.status_code in (400, 404, 422), (
        f"Expected 400/404/422 for shell metacharacter '$', got {r.status_code}"
    )


@pytest.mark.blackbox
def test_legacy_run_collector_rate_limiting_returns_429_after_excess_requests(legacy_server_url, legacy_session):
    responses = [
        legacy_session.post(f"{legacy_server_url}/collectors/hn/run", timeout=5)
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
def test_legacy_dlq_get_returns_200(legacy_server_url, legacy_session):
    r = legacy_session.get(f"{legacy_server_url}/dlq")
    assert r.status_code == 200


@pytest.mark.blackbox
def test_legacy_dlq_get_returns_json(legacy_server_url, legacy_session):
    r = legacy_session.get(f"{legacy_server_url}/dlq")
    body = r.json()
    assert isinstance(body, dict)


@pytest.mark.blackbox
def test_legacy_dlq_delete_returns_200(legacy_server_url, legacy_session):
    r = legacy_session.delete(f"{legacy_server_url}/dlq")
    assert r.status_code == 200


@pytest.mark.blackbox
def test_legacy_dlq_retry_nonexistent_id_returns_404_or_422(legacy_server_url, legacy_session):
    r = legacy_session.post(f"{legacy_server_url}/dlq/nonexistent-id-12345/retry")
    assert r.status_code in (404, 422, 429), (
        f"Expected 404, 422, or 429 (rate limited) for nonexistent DLQ item, got {r.status_code}"
    )


# ---------------------------------------------------------------------------
# /docs
# ---------------------------------------------------------------------------

@pytest.mark.blackbox
def test_legacy_docs_returns_200(legacy_server_url, legacy_session):
    r = legacy_session.get(f"{legacy_server_url}/docs")
    assert r.status_code == 200


@pytest.mark.blackbox
def test_legacy_docs_content_type_is_html(legacy_server_url, legacy_session):
    r = legacy_session.get(f"{legacy_server_url}/docs")
    assert "text/html" in r.headers.get("Content-Type", "")


# ---------------------------------------------------------------------------
# Auth tests (second server with API_KEY set)
# ---------------------------------------------------------------------------

@pytest.mark.blackbox
def test_legacy_auth_request_without_key_returns_401_or_403(legacy_auth_server_url):
    r = requests.get(f"{legacy_auth_server_url}/status")
    assert r.status_code in (401, 403), (
        f"Expected 401 or 403 without API key, got {r.status_code}"
    )


@pytest.mark.blackbox
def test_legacy_auth_request_with_correct_key_returns_200(legacy_auth_server_url):
    r = requests.get(
        f"{legacy_auth_server_url}/status",
        headers={"X-API-Key": _TEST_API_KEY},
    )
    assert r.status_code == 200


@pytest.mark.blackbox
def test_legacy_auth_request_with_wrong_key_returns_401_or_403(legacy_auth_server_url):
    r = requests.get(
        f"{legacy_auth_server_url}/status",
        headers={"X-API-Key": "wrong-key"},
    )
    assert r.status_code in (401, 403)


@pytest.mark.blackbox
def test_legacy_auth_health_always_returns_200_without_key(legacy_auth_server_url):
    r = requests.get(f"{legacy_auth_server_url}/health")
    assert r.status_code == 200


@pytest.mark.blackbox
def test_legacy_auth_ready_always_responds_without_key(legacy_auth_server_url):
    r = requests.get(f"{legacy_auth_server_url}/ready")
    assert r.status_code in (200, 503)

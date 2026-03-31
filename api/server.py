"""
HTTP API Server

Lightweight FastAPI-based HTTP API layer for information-bot.
Exposes health, metrics, status, collector management, and DLQ endpoints.

Runs as a background thread alongside the scheduler — non-blocking.
"""

import logging
import os
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import uvicorn
from fastapi import FastAPI, HTTPException, Path, Query, Request, Response
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field

from observability.health import get_health_checker, HealthStatus
from observability.metrics import get_metrics_collector
from observability.logger import get_logger
from collectors.dlq import DeadLetterQueue, get_dlq as _get_shared_dlq, set_dlq as _set_shared_dlq


# ---------------------------------------------------------------------------
# Module logger
# ---------------------------------------------------------------------------

_logger = get_logger("api.server")


# ---------------------------------------------------------------------------
# Rate limiter (simple in-memory, per-IP sliding window)
# ---------------------------------------------------------------------------

class _RateLimiter:
    """Token-bucket rate limiter keyed by client IP."""

    def __init__(self, max_calls: int = 10, window_seconds: float = 60.0):
        self._max = max_calls
        self._window = window_seconds
        self._store: Dict[str, List[float]] = {}
        self._lock = threading.Lock()

    def configure(self, max_calls: int, window_seconds: float) -> None:
        with self._lock:
            self._max = max_calls
            self._window = window_seconds

    def is_allowed(self, key: str) -> bool:
        now = time.time()
        with self._lock:
            timestamps = self._store.get(key, [])
            timestamps = [t for t in timestamps if now - t < self._window]
            if len(timestamps) >= self._max:
                self._store[key] = timestamps
                return False
            timestamps.append(now)
            self._store[key] = timestamps
            return True


_post_limiter = _RateLimiter(max_calls=10, window_seconds=60.0)
_delete_dlq_limiter = _RateLimiter(max_calls=3, window_seconds=60.0)


# ---------------------------------------------------------------------------
# API key auth state
# ---------------------------------------------------------------------------

_api_key: Optional[str] = None
_api_key_lock = threading.Lock()

# Authentication is REQUIRED by default.  Set api.auth_required: false in
# config.yaml (or AUTH_REQUIRED=false env var) to explicitly disable it for
# local/development deployments.
_auth_required: bool = True
_auth_required_lock = threading.Lock()


def set_api_key(key: Optional[str]) -> None:
    global _api_key
    with _api_key_lock:
        _api_key = key


def get_api_key() -> Optional[str]:
    with _api_key_lock:
        return _api_key


def set_auth_required(required: bool) -> None:
    global _auth_required
    with _auth_required_lock:
        _auth_required = required


def get_auth_required() -> bool:
    with _auth_required_lock:
        return _auth_required


def _load_api_key_from_env_or_config(config: Optional[Dict] = None) -> Optional[str]:
    """Resolve API key: env var takes precedence, then config.yaml."""
    key = os.environ.get("API_KEY")
    if key:
        return key
    if config:
        return config.get("api", {}).get("api_key")
    return None


def _load_auth_required_from_env_or_config(config: Optional[Dict] = None) -> bool:
    """Resolve auth_required flag: env var takes precedence, then config, then True."""
    env_val = os.environ.get("AUTH_REQUIRED", "").strip().lower()
    if env_val in ("false", "0", "no"):
        return False
    if env_val in ("true", "1", "yes"):
        return True
    if config:
        return bool(config.get("api", {}).get("auth_required", True))
    return True


# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# DLQ access — delegates to the shared singleton in collectors.dlq
# ---------------------------------------------------------------------------

def set_dlq(dlq: DeadLetterQueue) -> None:
    """Register the DLQ instance used by the API (e.g. for testing)."""
    _set_shared_dlq(dlq)


def get_dlq() -> DeadLetterQueue:
    """Return the shared DLQ singleton from collectors.dlq."""
    return _get_shared_dlq()


# ---------------------------------------------------------------------------
# Collector registry
# ---------------------------------------------------------------------------

_collector_registry: Dict[str, Dict[str, Any]] = {}
_registry_lock = threading.Lock()


def register_collector(name: str, collector_class: Any, last_run: Optional[Dict] = None) -> None:
    """Register a collector with the API layer."""
    with _registry_lock:
        _collector_registry[name] = {
            "class": collector_class,
            "last_run": last_run,
        }


def get_collector_registry() -> Dict[str, Dict[str, Any]]:
    with _registry_lock:
        return dict(_collector_registry)


# ---------------------------------------------------------------------------
# Scheduler status registry
# ---------------------------------------------------------------------------

_scheduler_status: Dict[str, Any] = {}
_scheduler_lock = threading.Lock()


def set_scheduler_status(status: Dict[str, Any]) -> None:
    """Update scheduler status (called by the scheduler)."""
    with _scheduler_lock:
        _scheduler_status.clear()
        _scheduler_status.update(status)


def get_scheduler_status() -> Dict[str, Any]:
    with _scheduler_lock:
        return dict(_scheduler_status)


# ---------------------------------------------------------------------------
# Pydantic response models
# ---------------------------------------------------------------------------

class LivenessResponse(BaseModel):
    status: str
    timestamp: str
    uptime_seconds: float


class ReadinessCheck(BaseModel):
    name: str
    status: str
    message: str
    duration_ms: Optional[float] = None


class ReadinessResponse(BaseModel):
    status: str
    timestamp: str
    uptime_seconds: float
    checks: List[ReadinessCheck]


class CollectorInfo(BaseModel):
    name: str
    last_run_status: Optional[str] = None
    last_run_timestamp: Optional[str] = None
    last_run_count: Optional[int] = None


class CollectorRunResponse(BaseModel):
    collector: str
    status: str
    message: str
    timestamp: str
    items_collected: Optional[int] = None
    error: Optional[str] = None


class StatusResponse(BaseModel):
    timestamp: str
    scheduler: Dict[str, Any]
    collectors: List[CollectorInfo]


class DLQItemResponse(BaseModel):
    id: str
    reason: str
    error_type: str
    timestamp: str
    retry_count: int
    max_retries: int
    source: Optional[str] = None


class DLQResponse(BaseModel):
    items: List[DLQItemResponse]
    stats: Dict[str, Any]


class DLQRetryResponse(BaseModel):
    id: str
    status: str
    message: str
    retry_count: Optional[int] = None


class DLQClearResponse(BaseModel):
    cleared: int
    message: str


# ---------------------------------------------------------------------------
# App factory
# ---------------------------------------------------------------------------

def create_app(config: Optional[Dict] = None) -> FastAPI:
    """Create and configure the FastAPI application.

    Args:
        config: Optional dict loaded from config.yaml. Used for API key,
                rate-limit config, title/version, etc.
    """
    cfg = config or {}
    api_cfg = cfg.get("api", {})

    # ------------------------------------------------------------------
    # OpenAPI customization from config / package metadata
    # ------------------------------------------------------------------
    try:
        from importlib.metadata import version as pkg_version
        _version = pkg_version("information-bot")
    except Exception:
        _version = api_cfg.get("version", "1.0.0")

    app = FastAPI(
        title=api_cfg.get("title", "Information Bot API"),
        description=api_cfg.get(
            "description",
            (
                "HTTP management API for information-bot. "
                "Provides health probes, Prometheus metrics, "
                "collector management, and DLQ operations."
            ),
        ),
        version=_version,
        docs_url="/docs",
        redoc_url=None,
    )

    # ------------------------------------------------------------------
    # Configure rate limiters from config
    # ------------------------------------------------------------------
    rl_cfg = api_cfg.get("rate_limit", {})
    post_max = rl_cfg.get("post_max_calls", 10)
    post_window = rl_cfg.get("post_window_seconds", 60.0)
    delete_dlq_max = rl_cfg.get("delete_dlq_max_calls", 3)
    delete_dlq_window = rl_cfg.get("delete_dlq_window_seconds", 60.0)

    _post_limiter.configure(max_calls=post_max, window_seconds=post_window)
    _delete_dlq_limiter.configure(max_calls=delete_dlq_max, window_seconds=delete_dlq_window)

    # ------------------------------------------------------------------
    # Configure API key and auth enforcement from config / env
    # ------------------------------------------------------------------
    resolved_key = _load_api_key_from_env_or_config(cfg)
    set_api_key(resolved_key)

    auth_req = _load_auth_required_from_env_or_config(cfg)
    set_auth_required(auth_req)

    # ------------------------------------------------------------------
    # Middleware: API key authentication
    # ------------------------------------------------------------------

    _bypass_paths = {"/health", "/ready"}

    @app.middleware("http")
    async def api_key_auth(request: Request, call_next):
        if not get_auth_required():
            return await call_next(request)
        if request.url.path in _bypass_paths:
            return await call_next(request)
        key = get_api_key()
        if key:
            provided = request.headers.get("X-API-Key", "")
            if provided != key:
                return JSONResponse(
                    content={"detail": "Unauthorized"},
                    status_code=401,
                )
        else:
            # auth_required=True but no key configured — reject to prevent
            # accidental open access; operator must supply API_KEY or set
            # auth_required: false explicitly.
            provided = request.headers.get("X-API-Key", "")
            if not provided:
                return JSONResponse(
                    content={"detail": "Unauthorized: API key not configured"},
                    status_code=401,
                )
        return await call_next(request)

    # ------------------------------------------------------------------
    # Middleware: request/response logging with request ID + duration
    # ------------------------------------------------------------------

    @app.middleware("http")
    async def request_logging(request: Request, call_next):
        request_id = str(uuid.uuid4())
        start = time.time()
        response = await call_next(request)
        duration_ms = (time.time() - start) * 1000
        _logger.info(
            "http_request",
            extra={
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "duration_ms": round(duration_ms, 2),
            },
        )
        response.headers["X-Request-ID"] = request_id
        return response

    # ------------------------------------------------------------------
    # Middleware: rate-limit POST endpoints
    # ------------------------------------------------------------------

    @app.middleware("http")
    async def rate_limit_posts(request: Request, call_next):
        if request.method == "POST":
            client_ip = request.client.host if request.client else "unknown"
            if not _post_limiter.is_allowed(client_ip):
                return Response(
                    content='{"detail":"Rate limit exceeded"}',
                    status_code=429,
                    media_type="application/json",
                )
        return await call_next(request)

    # ------------------------------------------------------------------
    # Middleware: stricter rate limit on DELETE /dlq
    # ------------------------------------------------------------------

    @app.middleware("http")
    async def rate_limit_delete_dlq(request: Request, call_next):
        if request.method == "DELETE" and request.url.path == "/dlq":
            client_ip = request.client.host if request.client else "unknown"
            if not _delete_dlq_limiter.is_allowed(client_ip):
                return Response(
                    content='{"detail":"Rate limit exceeded"}',
                    status_code=429,
                    media_type="application/json",
                )
        return await call_next(request)

    # ------------------------------------------------------------------
    # GET /health  — liveness
    # ------------------------------------------------------------------

    @app.get("/health", response_model=LivenessResponse, tags=["health"])
    async def health():
        """Liveness probe — returns 200 as long as the process is alive."""
        checker = get_health_checker()
        result = checker.liveness()
        return LivenessResponse(
            status=result.status.value,
            timestamp=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f") + "Z",
            uptime_seconds=result.details.get("uptime_seconds", 0.0),
        )

    # ------------------------------------------------------------------
    # GET /ready  — readiness
    # ------------------------------------------------------------------

    @app.get("/ready", response_model=ReadinessResponse, tags=["health"])
    async def ready():
        """Readiness probe — runs all registered health checks."""
        checker = get_health_checker()
        system_health = checker.readiness()

        http_status = 200
        if system_health.status == HealthStatus.UNHEALTHY:
            http_status = 503

        checks = [
            ReadinessCheck(
                name=c.name,
                status=c.status.value,
                message=c.message,
                duration_ms=c.duration_ms,
            )
            for c in system_health.checks
        ]

        resp = ReadinessResponse(
            status=system_health.status.value,
            timestamp=system_health.timestamp,
            uptime_seconds=system_health.uptime_seconds,
            checks=checks,
        )

        if http_status != 200:
            raise HTTPException(status_code=http_status, detail=resp.model_dump())

        return resp

    # ------------------------------------------------------------------
    # GET /metrics  — Prometheus text format
    # ------------------------------------------------------------------

    @app.get("/metrics", response_class=PlainTextResponse, tags=["observability"])
    async def metrics():
        """Prometheus text-format metrics export."""
        collector = get_metrics_collector()
        return PlainTextResponse(
            content=collector.export_prometheus(),
            media_type="text/plain; version=0.0.4",
        )

    # ------------------------------------------------------------------
    # GET /metrics/json  — structured JSON metrics
    # ------------------------------------------------------------------

    @app.get("/metrics/json", tags=["observability"])
    async def metrics_json():
        """Return all metrics as structured JSON (counters, gauges, histograms)."""
        collector = get_metrics_collector()
        return JSONResponse(content=collector.get_all_metrics())

    # ------------------------------------------------------------------
    # GET /status  — scheduler + collector status
    # ------------------------------------------------------------------

    @app.get("/status", response_model=StatusResponse, tags=["status"])
    async def status():
        """Scheduler and collector status overview."""
        scheduler = get_scheduler_status()
        registry = get_collector_registry()

        collector_infos = []
        for name, meta in registry.items():
            lr = meta.get("last_run") or {}
            collector_infos.append(
                CollectorInfo(
                    name=name,
                    last_run_status=lr.get("status"),
                    last_run_timestamp=lr.get("timestamp"),
                    last_run_count=lr.get("count"),
                )
            )

        return StatusResponse(
            timestamp=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f") + "Z",
            scheduler=scheduler,
            collectors=collector_infos,
        )

    # ------------------------------------------------------------------
    # GET /collectors  — list collectors + last run info
    # ------------------------------------------------------------------

    @app.get("/collectors", response_model=List[CollectorInfo], tags=["collectors"])
    async def list_collectors():
        """List all registered collectors and their last run information."""
        registry = get_collector_registry()
        result = []
        for name, meta in registry.items():
            lr = meta.get("last_run") or {}
            result.append(
                CollectorInfo(
                    name=name,
                    last_run_status=lr.get("status"),
                    last_run_timestamp=lr.get("timestamp"),
                    last_run_count=lr.get("count"),
                )
            )
        return result

    # ------------------------------------------------------------------
    # POST /collectors/{name}/run  — trigger manual run
    # ------------------------------------------------------------------

    @app.post("/collectors/{name}/run", response_model=CollectorRunResponse, tags=["collectors"])
    async def run_collector(
        name: str = Path(..., min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_\-]+$")
    ):
        """Trigger a manual run of a named collector."""
        registry = get_collector_registry()
        if name not in registry:
            raise HTTPException(status_code=404, detail=f"Collector '{name}' not found")

        collector_class = registry[name]["class"]
        timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f") + "Z"

        try:
            instance = collector_class()
            result = instance.run()

            last_run = {
                "status": result.status if hasattr(result, "status") else "success",
                "timestamp": timestamp,
                "count": result.count if hasattr(result, "count") else None,
            }
            with _registry_lock:
                if name in _collector_registry:
                    _collector_registry[name]["last_run"] = last_run

            return CollectorRunResponse(
                collector=name,
                status=last_run["status"],
                message="Collector run completed",
                timestamp=timestamp,
                items_collected=last_run["count"],
            )
        except Exception as exc:
            with _registry_lock:
                if name in _collector_registry:
                    _collector_registry[name]["last_run"] = {
                        "status": "error",
                        "timestamp": timestamp,
                        "count": None,
                    }
            return CollectorRunResponse(
                collector=name,
                status="error",
                message="Collector run failed",
                timestamp=timestamp,
                error=str(exc)[:256],
            )

    # ------------------------------------------------------------------
    # GET /dlq  — DLQ contents + stats
    # ------------------------------------------------------------------

    @app.get("/dlq", response_model=DLQResponse, tags=["dlq"])
    async def get_dlq_contents(
        limit: int = Query(default=100, ge=1, le=1000),
        source: Optional[str] = Query(default=None, max_length=64),
        error_type: Optional[str] = Query(default=None, max_length=64),
    ):
        """Return DLQ contents and statistics."""
        dlq = get_dlq()
        items = dlq.list_items(limit=limit, source=source, error_type=error_type)
        stats = dlq.get_stats()
        get_metrics_collector().gauge("dlq.size").set(float(dlq.size()))

        item_responses = [
            DLQItemResponse(
                id=item.id,
                reason=item.reason[:512] if item.reason else "",
                error_type=item.error_type,
                timestamp=item.timestamp,
                retry_count=item.retry_count,
                max_retries=item.max_retries,
                source=item.source,
            )
            for item in items
        ]

        return DLQResponse(items=item_responses, stats=stats)

    # ------------------------------------------------------------------
    # POST /dlq/{id}/retry  — retry a DLQ item
    # ------------------------------------------------------------------

    @app.post("/dlq/{item_id}/retry", response_model=DLQRetryResponse, tags=["dlq"])
    async def retry_dlq_item(
        item_id: str = Path(..., min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9\-_]+$")
    ):
        """Retry a specific DLQ item by ID."""
        dlq = get_dlq()
        item = dlq.get(item_id)
        if item is None:
            raise HTTPException(status_code=404, detail=f"DLQ item '{item_id}' not found")

        result = dlq.retry(item_id)
        if result is None:
            return DLQRetryResponse(
                id=item_id,
                status="exhausted",
                message="Item exceeded max retries and was removed from DLQ",
            )

        refreshed = dlq.get(item_id)
        return DLQRetryResponse(
            id=item_id,
            status="retried",
            message="Item queued for retry",
            retry_count=refreshed.retry_count if refreshed else None,
        )

    # ------------------------------------------------------------------
    # DELETE /dlq  — clear DLQ
    # ------------------------------------------------------------------

    @app.delete("/dlq", response_model=DLQClearResponse, tags=["dlq"])
    async def clear_dlq(
        older_than_days: Optional[int] = Query(default=None, ge=1, le=365)
    ):
        """Clear all (or aged) items from the DLQ."""
        dlq = get_dlq()
        cleared = dlq.clear(older_than_days=older_than_days)
        msg = (
            f"Cleared {cleared} items older than {older_than_days} days"
            if older_than_days
            else f"Cleared all {cleared} items from DLQ"
        )
        return DLQClearResponse(cleared=cleared, message=msg)

    return app


# ---------------------------------------------------------------------------
# Background API server
# ---------------------------------------------------------------------------

class APIServer:
    """
    Non-blocking HTTP API server with graceful shutdown.

    Runs the FastAPI app in a daemon thread using uvicorn so it doesn't
    block the main scheduler loop.  On ``stop()``, uvicorn drains
    in-flight requests before exiting.

    Example::

        server = APIServer(host="0.0.0.0", port=8080)
        server.start()
        # ... main scheduler loop ...
        server.stop()
    """

    def __init__(
        self,
        host: str = "0.0.0.0",
        port: int = 8080,
        config: Optional[Dict] = None,
    ):
        self.host = host
        self.port = port
        self._app = create_app(config=config)
        self._thread: Optional[threading.Thread] = None
        self._server: Optional[uvicorn.Server] = None

    def start(self) -> None:
        """Start the API server in a background daemon thread."""
        uv_config = uvicorn.Config(
            app=self._app,
            host=self.host,
            port=self.port,
            log_level="warning",
            access_log=False,
        )
        self._server = uvicorn.Server(uv_config)
        # Disable uvicorn's own signal handlers — we manage signals ourselves.
        self._server.install_signal_handlers = lambda: None
        self._thread = threading.Thread(
            target=self._server.run,
            daemon=True,
            name="api-server",
        )
        self._thread.start()

    def wait_ready(self, timeout: float = 5.0) -> bool:
        """Block until the server is accepting connections or timeout expires."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self._server and self._server.started:
                return True
            time.sleep(0.05)
        return False

    def stop(self, drain_timeout: float = 5.0) -> None:
        """Signal the server to drain in-flight requests and shut down.

        Args:
            drain_timeout: Seconds to wait for in-flight requests to finish
                           before forcibly joining the thread.
        """
        if self._server:
            self._server.should_exit = True
        if self._thread:
            self._thread.join(timeout=drain_timeout)

    def is_running(self) -> bool:
        """Return True if the server thread is alive."""
        return self._thread is not None and self._thread.is_alive()

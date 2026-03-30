#!/usr/bin/env python3
"""
Information Bot - Main Entrypoint

Starts the scheduler (periodic data collection) and the API/health server
together in a single process using background threads.

Usage:
    python main.py

Environment variables:
    API_PORT        HTTP port for the health/API server (default: 8080)
    DATABASE_PATH   Path to SQLite database (default: /data/infobot.db)
    LOG_LEVEL       Logging level: DEBUG, INFO, WARNING, ERROR (default: INFO)
    LOG_FORMAT      Log format: json or text (default: json)
    LOG_FILE        Path to log file (default: none, stdout only)
    SCHEDULER_INTERVAL_SECONDS  How often to run collectors (default: 3600)
"""

import os
import signal
import sys
import threading
import time
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from observability import configure_logging, get_logger, get_health_checker
from observability.health import HealthStatus, HealthCheckResult, register_default_checks
from storage import Database

# ---------------------------------------------------------------------------
# Configuration from environment
# ---------------------------------------------------------------------------

API_PORT = int(os.environ.get("API_PORT", "8080"))
DATABASE_PATH = os.environ.get("DATABASE_PATH", "/data/infobot.db")
LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO")
LOG_FORMAT = os.environ.get("LOG_FORMAT", "json")
LOG_FILE = os.environ.get("LOG_FILE", "")
SCHEDULER_INTERVAL = int(os.environ.get("SCHEDULER_INTERVAL_SECONDS", "3600"))

# ---------------------------------------------------------------------------
# Global state
# ---------------------------------------------------------------------------

_shutdown_event = threading.Event()
_db: Database = None
_health = get_health_checker()


# ---------------------------------------------------------------------------
# Health API server
# ---------------------------------------------------------------------------

class HealthHandler(BaseHTTPRequestHandler):
    """Minimal HTTP handler exposing /health and /metrics endpoints."""

    def log_message(self, fmt, *args):
        logger = get_logger("http")
        logger.debug(fmt % args)

    def do_GET(self):
        if self.path in ("/health", "/healthz"):
            self._handle_health()
        elif self.path == "/ready":
            self._handle_ready()
        else:
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b"Not found")

    def _handle_health(self):
        status = _health.check_health()
        body = json.dumps(status.to_dict()).encode()
        http_code = 200 if status.status != HealthStatus.UNHEALTHY else 503
        self.send_response(http_code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _handle_ready(self):
        """Readiness probe — returns 200 only when fully initialised."""
        if _db is None:
            self.send_response(503)
            self.end_headers()
            self.wfile.write(b"not ready")
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")


def _run_api_server():
    logger = get_logger("api_server")
    server = HTTPServer(("0.0.0.0", API_PORT), HealthHandler)
    server.timeout = 1.0  # allow periodic shutdown checks
    logger.info(f"API server listening on port {API_PORT}")
    while not _shutdown_event.is_set():
        server.handle_request()
    server.server_close()
    logger.info("API server stopped")


# ---------------------------------------------------------------------------
# Scheduler
# ---------------------------------------------------------------------------

def _run_scheduler():
    """Run data-collection collectors on a fixed interval."""
    logger = get_logger("scheduler")
    logger.info(f"Scheduler started (interval={SCHEDULER_INTERVAL}s)")

    while not _shutdown_event.is_set():
        logger.info("Scheduler tick — running collectors")
        try:
            _collect_all()
        except Exception as exc:
            logger.error(f"Collector run failed: {exc}", exc_info=True)

        # Sleep in small increments so we can react to shutdown quickly
        deadline = time.monotonic() + SCHEDULER_INTERVAL
        while time.monotonic() < deadline and not _shutdown_event.is_set():
            time.sleep(1)

    logger.info("Scheduler stopped")


def _collect_all():
    """Import and run all enabled collectors from config."""
    logger = get_logger("scheduler")

    try:
        from config.config import load_config
        cfg = load_config()
        enabled = cfg.get_enabled_collectors()
    except Exception as exc:
        logger.warning(f"Could not load collector config: {exc}; skipping run")
        return

    if not enabled:
        logger.info("No collectors enabled — heartbeat only")
        return

    from collectors.github import fetch_trending
    from collectors.hn import fetch_top_stories
    from collectors.rss import RSSCollector

    collector_map = {
        "github": lambda cfg: _run_github(cfg, logger),
        "hn": lambda cfg: _run_hn(cfg, logger),
        "rss": lambda cfg: _run_rss(cfg, logger),
    }

    for name, collector_cfg in enabled.items():
        runner = collector_map.get(name)
        if runner is None:
            logger.warning(f"Unknown collector '{name}' in config — skipping")
            continue
        try:
            runner(collector_cfg)
        except Exception as exc:
            logger.error(f"Collector '{name}' failed: {exc}", exc_info=True)


def _run_github(collector_cfg, logger):
    from collectors.github import fetch_trending
    timeout = collector_cfg.timeout
    repos = fetch_trending(timeout=timeout)
    logger.info(f"github: fetched {len(repos)} trending repos")


def _run_hn(collector_cfg, logger):
    from collectors.hn import fetch_top_stories
    timeout = collector_cfg.timeout
    stories = fetch_top_stories(timeout=timeout)
    logger.info(f"hn: fetched {len(stories)} top stories")


def _run_rss(collector_cfg, logger):
    from collectors.rss import RSSCollector
    feed_urls = collector_cfg.extra.get("feeds", [])
    if not feed_urls:
        logger.info("rss: no feeds configured in config.yaml extras — skipping")
        return
    for url in feed_urls:
        collector = RSSCollector(feed_url=url, timeout=collector_cfg.timeout)
        result = collector.run()
        logger.info(f"rss: fetched from {url} — status={result.status}")


# ---------------------------------------------------------------------------
# Signal handling
# ---------------------------------------------------------------------------

def _handle_signal(signum, frame):
    get_logger("main").info(f"Received signal {signum}, shutting down…")
    _shutdown_event.set()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    global _db

    # Configure logging first
    configure_logging(
        level=LOG_LEVEL,
        format=LOG_FORMAT,
        log_file=LOG_FILE if LOG_FILE else None,
    )
    logger = get_logger("main")
    logger.info("Information Bot starting up")

    # Ensure data directory exists
    db_path = Path(DATABASE_PATH)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    # Initialise database
    try:
        _db = Database(str(db_path))
        logger.info(f"Database initialised at {db_path}")
    except Exception as exc:
        logger.error(f"Failed to initialise database: {exc}", exc_info=True)
        sys.exit(1)

    # Register default health checks
    register_default_checks(_health)

    # Register a database health check
    def _check_db():
        try:
            _db.execute("SELECT 1")
            return HealthCheckResult(
                name="database",
                status=HealthStatus.HEALTHY,
                message="Database reachable",
            )
        except Exception as exc:
            return HealthCheckResult(
                name="database",
                status=HealthStatus.UNHEALTHY,
                message=f"Database error: {exc}",
            )

    _health.register_check("database", _check_db)

    # Signal handlers for graceful shutdown
    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    # Start API server thread (daemon so it dies if main thread exits)
    api_thread = threading.Thread(target=_run_api_server, name="api-server", daemon=True)
    api_thread.start()

    # Start scheduler thread
    scheduler_thread = threading.Thread(target=_run_scheduler, name="scheduler", daemon=True)
    scheduler_thread.start()

    logger.info("All components started — running until signal")

    # Wait for shutdown signal
    _shutdown_event.wait()

    logger.info("Waiting for threads to finish…")
    api_thread.join(timeout=5)
    scheduler_thread.join(timeout=5)
    logger.info("Information Bot shut down cleanly")


if __name__ == "__main__":
    main()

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
"""

import os
import signal
import sys
import threading
from pathlib import Path

from observability import configure_logging, get_logger
from observability.health import HealthCheckResult, HealthStatus, register_default_checks
from storage import Database

# ---------------------------------------------------------------------------
# Configuration from environment
# ---------------------------------------------------------------------------

API_PORT = int(os.environ.get("API_PORT", "8080"))
DATABASE_PATH = os.environ.get("DATABASE_PATH", "/data/infobot.db")
LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO")
LOG_FORMAT = os.environ.get("LOG_FORMAT", "json")
LOG_FILE = os.environ.get("LOG_FILE", "")

# ---------------------------------------------------------------------------
# Global state
# ---------------------------------------------------------------------------

_shutdown_event = threading.Event()
_db: Database = None


# ---------------------------------------------------------------------------
# Collector helpers (used by BotScheduler and directly testable)
# ---------------------------------------------------------------------------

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
    from collectors.github import GitHubCollector
    collector = GitHubCollector(timeout=collector_cfg.timeout)
    result = collector.run()
    logger.info(f"github: fetched {result.count or 0} trending repos — status={result.status}")


def _run_hn(collector_cfg, logger):
    from collectors.hn import HackerNewsCollector
    collector = HackerNewsCollector(timeout=collector_cfg.timeout)
    result = collector.run()
    logger.info(f"hn: fetched {result.count or 0} top stories — status={result.status}")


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

    configure_logging(
        level=LOG_LEVEL,
        format=LOG_FORMAT,
        log_file=LOG_FILE if LOG_FILE else None,
    )
    logger = get_logger("main")
    logger.info("Information Bot starting up")

    db_path = Path(DATABASE_PATH)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        _db = Database(str(db_path))
        logger.info(f"Database initialised at {db_path}")
    except Exception as exc:
        logger.error(f"Failed to initialise database: {exc}", exc_info=True)
        sys.exit(1)

    from observability import get_health_checker
    _health = get_health_checker()
    register_default_checks(_health)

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

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    from bot.scheduler import BotScheduler
    from api.server import APIServer

    scheduler = BotScheduler(db=_db)
    api_server = APIServer(host="0.0.0.0", port=API_PORT)

    try:
        scheduler.start()
        logger.info("Scheduler started")

        api_server.start()
        logger.info(f"API server started on port {API_PORT}")

        logger.info("All components started — running until signal")
        _shutdown_event.wait()

    finally:
        logger.info("Shutting down components…")
        scheduler.stop()
        api_server.stop()
        logger.info("Information Bot shut down cleanly")


if __name__ == "__main__":
    main()

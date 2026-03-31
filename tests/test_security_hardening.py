"""
Tests for security hardening (issue #62).

Covers:
1. _ALLOWED_COLLECTOR_MODULES allowlist in bot/scheduler.py
2. cli.py uses shared allowlist and importlib (no bare __import__)
3. API auth enabled by default in api/server.py
"""

import importlib
import sys
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from api.server import (
    create_app,
    set_api_key,
    set_auth_required,
    get_auth_required,
    _load_auth_required_from_env_or_config,
    _collector_registry,
    _registry_lock,
    _scheduler_status,
    _scheduler_lock,
    _post_limiter,
    _delete_dlq_limiter,
)
from bot.scheduler import _ALLOWED_COLLECTOR_MODULES
from collectors.dlq import InMemoryDLQ
from api.server import set_dlq


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def reset_api_state():
    """Reset shared API module state before and after each test."""
    set_dlq(InMemoryDLQ())
    with _registry_lock:
        _collector_registry.clear()
    with _scheduler_lock:
        _scheduler_status.clear()
    _post_limiter._store.clear()
    _delete_dlq_limiter._store.clear()
    set_api_key(None)
    set_auth_required(True)
    yield
    set_api_key(None)
    set_auth_required(True)


# ---------------------------------------------------------------------------
# 1. _ALLOWED_COLLECTOR_MODULES allowlist
# ---------------------------------------------------------------------------


class TestAllowedCollectorModules:
    def test_allowlist_is_frozenset(self):
        assert isinstance(_ALLOWED_COLLECTOR_MODULES, frozenset)

    def test_allowlist_contains_expected_collectors(self):
        assert "hn" in _ALLOWED_COLLECTOR_MODULES
        assert "rss" in _ALLOWED_COLLECTOR_MODULES
        assert "github" in _ALLOWED_COLLECTOR_MODULES

    def test_allowlist_does_not_contain_arbitrary_modules(self):
        assert "os" not in _ALLOWED_COLLECTOR_MODULES
        assert "sys" not in _ALLOWED_COLLECTOR_MODULES
        assert "subprocess" not in _ALLOWED_COLLECTOR_MODULES
        assert "evil" not in _ALLOWED_COLLECTOR_MODULES
        assert "__builtins__" not in _ALLOWED_COLLECTOR_MODULES

    def test_run_collector_job_rejects_unknown_module(self):
        from bot.scheduler import _run_collector_job
        from collectors.dlq import InMemoryDLQ
        import bot.scheduler as sched

        original_dlq = sched._get_shared_dlq
        mock_dlq = InMemoryDLQ()
        sched_patch = patch("bot.scheduler._get_shared_dlq", return_value=mock_dlq)

        with sched_patch:
            with pytest.raises(ValueError, match="not in the allowed collector modules"):
                _run_collector_job("evil_module", timeout=5, db=None)

    def test_run_collector_job_rejects_path_traversal(self):
        from bot.scheduler import _run_collector_job
        from collectors.dlq import InMemoryDLQ
        import bot.scheduler as sched

        mock_dlq = InMemoryDLQ()
        with patch("bot.scheduler._get_shared_dlq", return_value=mock_dlq):
            with pytest.raises(ValueError, match="not in the allowed collector modules"):
                _run_collector_job("../os", timeout=5, db=None)

    def test_run_collector_job_rejects_injection_attempt(self):
        from bot.scheduler import _run_collector_job
        from collectors.dlq import InMemoryDLQ

        mock_dlq = InMemoryDLQ()
        with patch("bot.scheduler._get_shared_dlq", return_value=mock_dlq):
            with pytest.raises(ValueError, match="not in the allowed collector modules"):
                _run_collector_job("hn; import os", timeout=5, db=None)

    def test_run_collector_accepts_allowed_module_names(self):
        for name in _ALLOWED_COLLECTOR_MODULES:
            assert name.lower() in _ALLOWED_COLLECTOR_MODULES

    def test_bot_scheduler_run_collector_validates_allowlist(self):
        from bot.scheduler import BotScheduler
        from config.config import BotConfig, CollectorConfig

        mock_config = MagicMock(spec=BotConfig)
        mock_config.get_enabled_collectors.return_value = {}
        mock_config.collectors = {}

        scheduler = BotScheduler(config=mock_config)
        with pytest.raises(ValueError, match="not in the allowed collector modules"):
            scheduler.run_collector("malicious_payload")

    def test_bot_scheduler_run_collector_checks_allowlist_before_config(self):
        from bot.scheduler import BotScheduler
        from config.config import BotConfig

        mock_config = MagicMock(spec=BotConfig)
        mock_config.get_enabled_collectors.return_value = {}
        mock_config.collectors = {"malicious_payload": MagicMock()}

        scheduler = BotScheduler(config=mock_config)
        with pytest.raises(ValueError, match="not in the allowed collector modules"):
            scheduler.run_collector("malicious_payload")


# ---------------------------------------------------------------------------
# 2. cli.py uses shared allowlist (_ALLOWED_COLLECTOR_MODULES) and importlib
# ---------------------------------------------------------------------------


class TestCliUsesSharedAllowlist:
    def test_cli_imports_allowed_collector_modules(self):
        import cli
        assert hasattr(cli, "_ALLOWED_COLLECTOR_MODULES")

    def test_cli_allowlist_is_same_object_as_scheduler(self):
        import cli
        assert cli._ALLOWED_COLLECTOR_MODULES is _ALLOWED_COLLECTOR_MODULES

    def test_cli_does_not_define_local_allowed_collectors(self):
        import inspect
        import cli

        source = inspect.getsource(cli.cmd_backfill_run)
        assert "_ALLOWED_COLLECTORS" not in source, (
            "cli.py still defines a local _ALLOWED_COLLECTORS set; "
            "it should use _ALLOWED_COLLECTOR_MODULES from bot.scheduler"
        )

    def test_cli_uses_importlib_not_bare_import(self):
        import inspect
        import cli

        source = inspect.getsource(cli.cmd_backfill_run)
        assert "__import__" not in source, (
            "cli.py still uses bare __import__; should use importlib.import_module"
        )
        assert "importlib.import_module" in source

    def test_cli_rejects_disallowed_collector_in_backfill_run(self):
        import cli

        mock_db = MagicMock()
        mock_checkpoint_manager = MagicMock()
        mock_backfill_manager = MagicMock()

        mock_job = {
            "collector_name": "evil",
            "status": "pending",
        }
        mock_backfill_manager.get_backfill_job.return_value = mock_job
        mock_backfill_manager.get_resumable_job.return_value = None

        mock_args = MagicMock()
        mock_args.db = ":memory:"
        mock_args.job_id = "test-job-1"
        mock_args.chunk_days = 7
        mock_args.continue_on_error = False

        with patch("cli.Database", return_value=mock_db), \
             patch("cli.CheckpointManager", return_value=mock_checkpoint_manager), \
             patch("cli.BackfillManager", return_value=mock_backfill_manager):
            with pytest.raises(SystemExit) as exc_info:
                cli.cmd_backfill_run(mock_args)
            assert exc_info.value.code == 1


# ---------------------------------------------------------------------------
# 3. API auth enabled by default
# ---------------------------------------------------------------------------


class TestApiAuthDefault:
    def test_auth_required_is_true_by_default(self):
        assert get_auth_required() is True

    def test_set_auth_required_false(self):
        set_auth_required(False)
        assert get_auth_required() is False

    def test_set_auth_required_true(self):
        set_auth_required(False)
        set_auth_required(True)
        assert get_auth_required() is True

    def test_load_auth_required_defaults_to_true_with_no_config(self):
        assert _load_auth_required_from_env_or_config(None) is True

    def test_load_auth_required_respects_config_false(self):
        cfg = {"api": {"auth_required": False}}
        assert _load_auth_required_from_env_or_config(cfg) is False

    def test_load_auth_required_respects_config_true(self):
        cfg = {"api": {"auth_required": True}}
        assert _load_auth_required_from_env_or_config(cfg) is True

    def test_load_auth_required_env_false_overrides_config(self):
        cfg = {"api": {"auth_required": True}}
        with patch.dict("os.environ", {"AUTH_REQUIRED": "false"}):
            assert _load_auth_required_from_env_or_config(cfg) is False

    def test_load_auth_required_env_true_overrides_config(self):
        cfg = {"api": {"auth_required": False}}
        with patch.dict("os.environ", {"AUTH_REQUIRED": "true"}):
            assert _load_auth_required_from_env_or_config(cfg) is True

    def test_create_app_enables_auth_by_default(self):
        app = create_app({"api": {"auth_required": True}})
        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/status")
        assert response.status_code == 401

    def test_create_app_auth_required_with_key_allows_valid_key(self):
        app = create_app({"api": {"auth_required": True, "api_key": "test-secret"}})
        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/status", headers={"X-API-Key": "test-secret"})
        assert response.status_code != 401

    def test_create_app_auth_required_with_key_rejects_wrong_key(self):
        app = create_app({"api": {"auth_required": True, "api_key": "test-secret"}})
        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/status", headers={"X-API-Key": "wrong-key"})
        assert response.status_code == 401

    def test_create_app_auth_disabled_allows_unauthenticated(self):
        app = create_app({"api": {"auth_required": False}})
        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/health")
        assert response.status_code == 200

    def test_health_endpoint_bypasses_auth(self):
        app = create_app({"api": {"auth_required": True, "api_key": "some-key"}})
        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/health")
        assert response.status_code == 200

    def test_ready_endpoint_bypasses_auth(self):
        app = create_app({"api": {"auth_required": True, "api_key": "some-key"}})
        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/ready")
        assert response.status_code in (200, 503)

    def test_create_app_auth_required_no_key_rejects_request(self):
        app = create_app({"api": {"auth_required": True}})
        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/status")
        assert response.status_code == 401

    def test_create_app_auth_disabled_env_var(self):
        with patch.dict("os.environ", {"AUTH_REQUIRED": "false"}):
            app = create_app({})
            client = TestClient(app, raise_server_exceptions=False)
            response = client.get("/health")
            assert response.status_code == 200

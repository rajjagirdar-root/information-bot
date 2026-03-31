"""
Tests for security hardening changes (issue #62):
1. Collector class allowlist in scheduler and CLI
2. Thread-safe RSS timeouts
3. API auth enabled by default
"""

from __future__ import annotations

import os
import sys
import unittest.mock as mock

import pytest

# ---------------------------------------------------------------------------
# 1. Collector allowlist — scheduler
# ---------------------------------------------------------------------------


class TestSchedulerCollectorAllowlist:
    def test_allowed_collector_names(self):
        from bot.scheduler import _ALLOWED_COLLECTOR_MODULES
        assert "hn" in _ALLOWED_COLLECTOR_MODULES
        assert "rss" in _ALLOWED_COLLECTOR_MODULES
        assert "github" in _ALLOWED_COLLECTOR_MODULES

    def test_disallowed_collector_raises_import_error(self):
        from bot.scheduler import _run_collector_job
        with pytest.raises(Exception) as exc_info:
            _run_collector_job("os", timeout=5)
        assert "allowlist" in str(exc_info.value).lower() or "import" in str(exc_info.value).lower()

    def test_disallowed_collector_with_path_traversal(self):
        from bot.scheduler import _run_collector_job
        with pytest.raises(Exception):
            _run_collector_job("../secrets", timeout=5)

    def test_disallowed_collector_with_shell_chars(self):
        from bot.scheduler import _run_collector_job
        with pytest.raises(Exception):
            _run_collector_job("os;ls", timeout=5)

    def test_allowlist_is_frozenset(self):
        from bot.scheduler import _ALLOWED_COLLECTOR_MODULES
        assert isinstance(_ALLOWED_COLLECTOR_MODULES, frozenset)


# ---------------------------------------------------------------------------
# 2. Collector allowlist — CLI
# ---------------------------------------------------------------------------


class TestCLICollectorAllowlist:
    def test_allowed_collectors_constant_exists(self):
        import cli
        assert hasattr(cli, "_ALLOWED_COLLECTORS")
        assert isinstance(cli._ALLOWED_COLLECTORS, frozenset)

    def test_cli_allowed_collectors_contents(self):
        import cli
        assert "hn" in cli._ALLOWED_COLLECTORS
        assert "rss" in cli._ALLOWED_COLLECTORS
        assert "github" in cli._ALLOWED_COLLECTORS

    def test_cli_uses_importlib_not_dunder_import(self):
        import ast
        import pathlib
        source = pathlib.Path(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))) + "/cli.py"
        ).read_text()
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                if isinstance(func, ast.Name) and func.id == "__import__":
                    pytest.fail("cli.py still uses __import__() — should use importlib.import_module()")


# ---------------------------------------------------------------------------
# 3. Thread-safe RSS timeouts
# ---------------------------------------------------------------------------


class TestRSSThreadSafeTimeout:
    def test_rss_collector_uses_urlopen_timeout(self):
        """RSSCollector.fetch() must pass timeout to urlopen, not socket.setdefaulttimeout."""
        import ast
        import pathlib
        source = pathlib.Path(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))) + "/collectors/rss.py"
        ).read_text()
        assert "socket.setdefaulttimeout" not in source, (
            "RSSCollector must not use socket.setdefaulttimeout (not thread-safe); "
            "use urlopen(req, timeout=...) instead"
        )

    def test_rss_collector_passes_timeout_to_urlopen(self):
        import ast
        import pathlib
        source = pathlib.Path(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))) + "/collectors/rss.py"
        ).read_text()
        assert "timeout=self.timeout" in source, (
            "RSSCollector.fetch() should pass timeout=self.timeout to urlopen"
        )


# ---------------------------------------------------------------------------
# 4. API auth always on
# ---------------------------------------------------------------------------


class TestAPIAuthAlwaysOn:
    def test_create_app_without_key_enforces_auth(self):
        """create_app() with no key auto-generates one and enforces auth."""
        from fastapi.testclient import TestClient
        from api.server import create_app
        app = create_app()
        with TestClient(app) as c:
            resp = c.get("/status")
            assert resp.status_code == 401, (
                "Expected 401 when no API key is provided — auth should be enforced by default"
            )

    def test_create_app_without_key_health_still_accessible(self):
        """Health endpoint bypasses auth even with auto-generated key."""
        from fastapi.testclient import TestClient
        from api.server import create_app
        app = create_app()
        with TestClient(app) as c:
            resp = c.get("/health")
            assert resp.status_code == 200

    def test_create_app_without_key_ready_still_accessible(self):
        """Readiness endpoint bypasses auth even with auto-generated key (not 401)."""
        from fastapi.testclient import TestClient
        from api.server import create_app
        app = create_app()
        with TestClient(app) as c:
            resp = c.get("/ready")
            assert resp.status_code != 401, (
                "Ready endpoint should not require auth"
            )

    def test_auto_generated_key_is_non_empty(self):
        """When no key is configured, a non-empty key is generated."""
        from api.server import create_app, get_api_key, set_api_key
        set_api_key(None)
        create_app()
        key = get_api_key()
        assert key is not None and len(key) > 0

    def test_explicit_key_in_config_is_used(self):
        """Explicitly configured API key takes precedence."""
        from fastapi.testclient import TestClient
        from api.server import create_app
        app = create_app(config={"api": {"api_key": "my-explicit-key"}})
        with TestClient(app) as c:
            assert c.get("/status", headers={"X-API-Key": "my-explicit-key"}).status_code == 200
            assert c.get("/status", headers={"X-API-Key": "wrong"}).status_code == 401

    def test_env_var_key_is_used(self, monkeypatch):
        """API_KEY env var is respected."""
        monkeypatch.setenv("API_KEY", "env-supplied-key")
        from fastapi.testclient import TestClient
        from api.server import create_app
        app = create_app()
        with TestClient(app) as c:
            assert c.get("/status", headers={"X-API-Key": "env-supplied-key"}).status_code == 200
            assert c.get("/status").status_code == 401

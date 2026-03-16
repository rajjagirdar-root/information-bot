"""
Tests for scheduler and config improvements:

- Per-collector concurrency limits (max_concurrent_runs)
- Jitter scheduling (jitter_seconds)
- DLQ integration with full traceback in metadata
- Prometheus metrics for scheduler lag
- Config hot-reload (reload_config)
- Config hot-reload watchdog watcher
"""

import json
import os
import tempfile
import textwrap
import time
from unittest.mock import MagicMock, patch, call

import pytest

from config.config import BotConfig, CollectorConfig, LoggingConfig, ConfigError, load_config, generate_schema
from bot.scheduler import BotScheduler, _run_collector_job, _scheduled_collector_wrapper, set_dlq, _get_dlq
from collectors.dlq import InMemoryDLQ


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_config(collectors=None, db_path="data/test.db"):
    if collectors is None:
        collectors = {
            "hn": CollectorConfig(
                name="hn",
                enabled=True,
                schedule="0 * * * *",
                timeout=10,
                max_concurrent_runs=1,
                jitter_seconds=0,
            ),
            "github": CollectorConfig(
                name="github",
                enabled=False,
                schedule="0 */6 * * *",
                timeout=30,
                max_concurrent_runs=2,
                jitter_seconds=5,
            ),
        }
    return BotConfig(
        database_path=db_path,
        logging=LoggingConfig(),
        collectors=collectors,
    )


def _write_yaml(tmp_path, content: str) -> str:
    p = tmp_path / "config.yaml"
    p.write_text(textwrap.dedent(content))
    return str(p)


# ---------------------------------------------------------------------------
# CollectorConfig: max_concurrent_runs
# ---------------------------------------------------------------------------

class TestMaxConcurrentRuns:
    def test_default_is_one(self):
        cfg = CollectorConfig(name="x", schedule="0 * * * *", timeout=10)
        assert cfg.max_concurrent_runs == 1

    def test_custom_value_parsed(self, tmp_path):
        path = _write_yaml(tmp_path, """
            collectors:
              hn:
                enabled: true
                schedule: "0 * * * *"
                timeout: 15
                max_concurrent_runs: 3
        """)
        config = load_config(path)
        assert config.collectors["hn"].max_concurrent_runs == 3

    def test_default_value_when_absent(self, tmp_path):
        path = _write_yaml(tmp_path, """
            collectors:
              hn:
                enabled: true
                schedule: "0 * * * *"
                timeout: 15
        """)
        config = load_config(path)
        assert config.collectors["hn"].max_concurrent_runs == 1

    def test_validation_rejects_zero(self):
        cfg = CollectorConfig(name="x", schedule="0 * * * *", timeout=10, max_concurrent_runs=0)
        with pytest.raises(ConfigError, match="max_concurrent_runs"):
            cfg.validate()

    def test_validation_rejects_negative(self):
        cfg = CollectorConfig(name="x", schedule="0 * * * *", timeout=10, max_concurrent_runs=-1)
        with pytest.raises(ConfigError, match="max_concurrent_runs"):
            cfg.validate()

    def test_validation_accepts_one(self):
        cfg = CollectorConfig(name="x", schedule="0 * * * *", timeout=10, max_concurrent_runs=1)
        cfg.validate()  # should not raise

    def test_validation_accepts_large_value(self):
        cfg = CollectorConfig(name="x", schedule="0 * * * *", timeout=10, max_concurrent_runs=10)
        cfg.validate()  # should not raise

    def test_scheduler_uses_max_instances(self):
        """BotScheduler passes max_concurrent_runs as max_instances to APScheduler."""
        config = _make_config(collectors={
            "hn": CollectorConfig(
                name="hn",
                enabled=True,
                schedule="0 * * * *",
                timeout=10,
                max_concurrent_runs=3,
                jitter_seconds=0,
            )
        })
        scheduler = BotScheduler(config=config)
        scheduler.start()
        try:
            jobs = scheduler._scheduler.get_jobs()
            hn_job = next(j for j in jobs if "hn" in j.name)
            assert hn_job.max_instances == 3
        finally:
            scheduler.stop()


# ---------------------------------------------------------------------------
# CollectorConfig: jitter_seconds
# ---------------------------------------------------------------------------

class TestJitterSeconds:
    def test_default_is_zero(self):
        cfg = CollectorConfig(name="x", schedule="0 * * * *", timeout=10)
        assert cfg.jitter_seconds == 0

    def test_custom_value_parsed(self, tmp_path):
        path = _write_yaml(tmp_path, """
            collectors:
              hn:
                enabled: true
                schedule: "0 * * * *"
                timeout: 15
                jitter_seconds: 60
        """)
        config = load_config(path)
        assert config.collectors["hn"].jitter_seconds == 60

    def test_default_value_when_absent(self, tmp_path):
        path = _write_yaml(tmp_path, """
            collectors:
              hn:
                enabled: true
                schedule: "0 * * * *"
                timeout: 15
        """)
        config = load_config(path)
        assert config.collectors["hn"].jitter_seconds == 0

    def test_validation_rejects_negative(self):
        cfg = CollectorConfig(name="x", schedule="0 * * * *", timeout=10, jitter_seconds=-1)
        with pytest.raises(ConfigError, match="jitter_seconds"):
            cfg.validate()

    def test_validation_accepts_zero(self):
        cfg = CollectorConfig(name="x", schedule="0 * * * *", timeout=10, jitter_seconds=0)
        cfg.validate()  # should not raise

    def test_validation_accepts_positive(self):
        cfg = CollectorConfig(name="x", schedule="0 * * * *", timeout=10, jitter_seconds=30)
        cfg.validate()  # should not raise

    def test_jitter_applied_in_run_collector_job(self):
        """_run_collector_job sleeps when jitter_seconds > 0."""
        dlq = InMemoryDLQ()
        set_dlq(dlq)

        with patch("bot.scheduler.time.sleep") as mock_sleep, \
             patch("bot.scheduler.random.uniform", return_value=5.0) as mock_rand, \
             patch("importlib.import_module", side_effect=ImportError("no module")):
            with pytest.raises(ImportError):
                _run_collector_job("hn", 10, jitter_seconds=30)

            mock_rand.assert_called_once_with(0, 30)
            mock_sleep.assert_called_once_with(5.0)

    def test_no_jitter_no_sleep(self):
        """_run_collector_job does NOT sleep when jitter_seconds=0."""
        dlq = InMemoryDLQ()
        set_dlq(dlq)

        with patch("bot.scheduler.time.sleep") as mock_sleep, \
             patch("importlib.import_module", side_effect=ImportError("no module")):
            with pytest.raises(ImportError):
                _run_collector_job("hn", 10, jitter_seconds=0)

            mock_sleep.assert_not_called()


# ---------------------------------------------------------------------------
# DLQ: full traceback in metadata
# ---------------------------------------------------------------------------

class TestDLQTraceback:
    def _mock_module_raising(self, exc):
        mock_module = MagicMock()
        mock_cls = MagicMock(side_effect=exc)
        mock_module.SomeCollector = mock_cls
        return mock_module

    def test_exception_dlq_item_has_traceback(self):
        dlq = InMemoryDLQ()
        set_dlq(dlq)

        error = RuntimeError("something went wrong")

        with patch("importlib.import_module", side_effect=error):
            with pytest.raises(RuntimeError):
                _run_collector_job("hn", 10, jitter_seconds=0)

        assert dlq.size() == 1
        item = dlq.list_items()[0]
        assert item.metadata is not None
        assert "traceback" in item.metadata
        tb = item.metadata["traceback"]
        assert "RuntimeError" in tb
        assert "something went wrong" in tb

    def test_traceback_contains_frame_info(self):
        """Traceback should include file/line information."""
        dlq = InMemoryDLQ()
        set_dlq(dlq)

        with patch("importlib.import_module", side_effect=ValueError("bad value")):
            with pytest.raises(ValueError):
                _run_collector_job("hn", 10, jitter_seconds=0)

        item = dlq.list_items()[0]
        tb = item.metadata["traceback"]
        assert "Traceback" in tb or "File" in tb

    def test_non_exception_failure_no_traceback_required(self):
        """Non-exception failures (bad status) don't need traceback — just a DLQ entry."""
        from collectors.base import BaseCollector, CollectorResult

        class FailCollector(BaseCollector):
            def fetch(self):
                return {}

            def parse(self, raw):
                return []

            def run(self):
                from datetime import datetime
                return CollectorResult(
                    status="error",
                    collector="FailCollector",
                    timestamp=datetime.utcnow().isoformat(),
                    error="downstream failure",
                )

        dlq = InMemoryDLQ()
        set_dlq(dlq)

        mock_module = MagicMock()
        mock_module.FailCollector = FailCollector

        with patch("importlib.import_module", return_value=mock_module):
            _run_collector_job("hn", 10, jitter_seconds=0)

        assert dlq.size() == 1
        item = dlq.list_items()[0]
        assert item.reason == "downstream failure"


# ---------------------------------------------------------------------------
# Scheduler lag metric
# ---------------------------------------------------------------------------

class TestSchedulerLag:
    def test_lag_metric_recorded_when_scheduled_time_provided(self):
        """_run_collector_job records scheduler.lag_seconds when scheduled_time is given."""
        dlq = InMemoryDLQ()
        set_dlq(dlq)

        # Use a scheduled_time 2 seconds in the past
        scheduled_time = time.time() - 2.0

        with patch("importlib.import_module", side_effect=ImportError("no module")):
            with pytest.raises(ImportError):
                _run_collector_job("hn", 10, jitter_seconds=0, scheduled_time=scheduled_time)

        from observability import get_metrics_collector
        metrics = get_metrics_collector()
        all_metrics = metrics.get_all_metrics()
        lag_keys = [k for k in all_metrics["histograms"] if "lag_seconds" in k and "hn" in k]
        assert lag_keys, "scheduler.lag_seconds histogram not recorded"
        summary = all_metrics["histograms"][lag_keys[0]]["summary"]
        assert summary["count"] >= 1
        assert summary["min"] >= 0

    def test_lag_metric_not_recorded_when_no_scheduled_time(self):
        """_run_collector_job skips lag metric when scheduled_time is None."""
        from observability import get_metrics_collector
        metrics = get_metrics_collector()
        # Snapshot before
        before = metrics.get_all_metrics()
        before_lag_count = sum(
            v["summary"]["count"]
            for k, v in before["histograms"].items()
            if "lag_seconds" in k and "no_sched" in k
        )

        dlq = InMemoryDLQ()
        set_dlq(dlq)
        with patch("importlib.import_module", side_effect=ImportError("x")):
            with pytest.raises(ImportError):
                _run_collector_job("no_sched", 10, jitter_seconds=0, scheduled_time=None)

        after = metrics.get_all_metrics()
        after_lag_count = sum(
            v["summary"]["count"]
            for k, v in after["histograms"].items()
            if "lag_seconds" in k and "no_sched" in k
        )
        assert after_lag_count == before_lag_count

    def test_scheduled_wrapper_passes_scheduled_time(self):
        """_scheduled_collector_wrapper passes a scheduled_time to _run_collector_job."""
        with patch("bot.scheduler._run_collector_job") as mock_run, \
             patch("bot.scheduler.time.time", return_value=1000.0):
            _scheduled_collector_wrapper("hn", 10, 0)
            mock_run.assert_called_once()
            call_kwargs = mock_run.call_args[1]
            assert call_kwargs.get("scheduled_time") == 1000.0


# ---------------------------------------------------------------------------
# Config hot-reload
# ---------------------------------------------------------------------------

class TestConfigHotReload:
    def test_reload_config_updates_collectors(self, tmp_path):
        """reload_config() re-reads the file and re-registers collectors."""
        path = _write_yaml(tmp_path, """
            collectors:
              hn:
                enabled: true
                schedule: "0 * * * *"
                timeout: 10
        """)
        scheduler = BotScheduler(config_path=path, watch=False)
        scheduler.start()
        try:
            assert "hn" in scheduler.get_job_names()
            assert "rss" not in scheduler.get_job_names()

            # Update config to add rss, disable hn
            (tmp_path / "config.yaml").write_text(textwrap.dedent("""
                collectors:
                  rss:
                    enabled: true
                    schedule: "*/30 * * * *"
                    timeout: 20
            """))
            scheduler.reload_config()

            assert "rss" in scheduler.get_job_names()
            assert "hn" not in scheduler.get_job_names()
        finally:
            scheduler.stop()

    def test_reload_with_no_config_path_logs_warning(self):
        """reload_config() when no config_path is set should log a warning and not crash."""
        config = _make_config()
        scheduler = BotScheduler(config=config, watch=False)
        # config_path is None — should log warning and return without error
        scheduler.reload_config()

    def test_reload_invalid_yaml_keeps_existing_config(self, tmp_path):
        """reload_config() with invalid YAML keeps the old config and does not raise."""
        path = _write_yaml(tmp_path, """
            collectors:
              hn:
                enabled: true
                schedule: "0 * * * *"
                timeout: 10
        """)
        scheduler = BotScheduler(config_path=path, watch=False)
        scheduler.start()
        try:
            original_names = list(scheduler.get_job_names())

            # Write invalid YAML
            (tmp_path / "config.yaml").write_text(": invalid: yaml: [")
            scheduler.reload_config()

            # Config should be unchanged
            assert scheduler.get_job_names() == original_names
        finally:
            scheduler.stop()

    def test_start_config_watcher_starts_observer(self, tmp_path):
        """_start_config_watcher starts a watchdog Observer."""
        pytest.importorskip("watchdog")
        path = _write_yaml(tmp_path, """
            collectors:
              hn:
                enabled: true
                schedule: "0 * * * *"
                timeout: 10
        """)
        scheduler = BotScheduler(config_path=path, watch=True)
        scheduler.start()
        try:
            assert scheduler._file_observer is not None
            assert scheduler._file_observer.is_alive()
        finally:
            scheduler.stop()
        assert not scheduler._file_observer.is_alive() if scheduler._file_observer else True

    def test_stop_stops_config_watcher(self, tmp_path):
        """stop() stops the watchdog observer."""
        pytest.importorskip("watchdog")
        path = _write_yaml(tmp_path, """
            collectors:
              hn:
                enabled: true
                schedule: "0 * * * *"
                timeout: 10
        """)
        scheduler = BotScheduler(config_path=path, watch=True)
        scheduler.start()
        assert scheduler._file_observer is not None
        scheduler.stop()
        assert scheduler._file_observer is None

    def test_watch_false_no_observer(self, tmp_path):
        """watch=False should not start a watchdog observer."""
        path = _write_yaml(tmp_path, """
            collectors:
              hn:
                enabled: true
                schedule: "0 * * * *"
                timeout: 10
        """)
        scheduler = BotScheduler(config_path=path, watch=False)
        scheduler.start()
        try:
            assert scheduler._file_observer is None
        finally:
            scheduler.stop()

    def test_watch_with_no_config_path_no_observer(self):
        """watch=True but no config_path should not start an observer."""
        config = _make_config()
        scheduler = BotScheduler(config=config, watch=True)
        scheduler.start()
        try:
            assert scheduler._file_observer is None
        finally:
            scheduler.stop()

    def test_watchdog_not_installed_no_observer(self, tmp_path):
        """When watchdog is not installed, watcher silently does nothing."""
        path = _write_yaml(tmp_path, """
            collectors:
              hn:
                enabled: true
                schedule: "0 * * * *"
                timeout: 10
        """)
        scheduler = BotScheduler(config_path=path, watch=True)
        with patch("builtins.__import__", side_effect=ImportError("no watchdog")):
            scheduler._start_config_watcher()
        assert scheduler._file_observer is None


# ---------------------------------------------------------------------------
# generate_schema
# ---------------------------------------------------------------------------

class TestGenerateSchema:
    def test_returns_dict(self):
        schema = generate_schema()
        assert isinstance(schema, dict)

    def test_has_schema_key(self):
        schema = generate_schema()
        assert "$schema" in schema

    def test_top_level_properties(self):
        schema = generate_schema()
        props = schema["properties"]
        assert "database" in props
        assert "logging" in props
        assert "collectors" in props

    def test_collector_properties_include_new_fields(self):
        schema = generate_schema()
        collector_item_props = schema["properties"]["collectors"]["additionalProperties"]["properties"]
        assert "max_concurrent_runs" in collector_item_props
        assert "jitter_seconds" in collector_item_props
        assert "timeout" in collector_item_props
        assert "schedule" in collector_item_props
        assert "enabled" in collector_item_props

    def test_max_concurrent_runs_minimum_is_one(self):
        schema = generate_schema()
        mcr = schema["properties"]["collectors"]["additionalProperties"]["properties"]["max_concurrent_runs"]
        assert mcr["minimum"] == 1

    def test_jitter_seconds_minimum_is_zero(self):
        schema = generate_schema()
        js = schema["properties"]["collectors"]["additionalProperties"]["properties"]["jitter_seconds"]
        assert js["minimum"] == 0

    def test_schema_is_json_serializable(self):
        schema = generate_schema()
        serialized = json.dumps(schema)
        restored = json.loads(serialized)
        assert restored["properties"]["database"]["properties"]["path"]["type"] == "string"

    def test_logging_level_enum(self):
        schema = generate_schema()
        level_prop = schema["properties"]["logging"]["properties"]["level"]
        assert "enum" in level_prop
        assert "INFO" in level_prop["enum"]
        assert "DEBUG" in level_prop["enum"]


# ---------------------------------------------------------------------------
# CLI: config validate
# ---------------------------------------------------------------------------

class TestCLIConfigValidate:
    def test_valid_config_exits_zero(self, tmp_path):
        path = _write_yaml(tmp_path, """
            collectors:
              hn:
                enabled: true
                schedule: "0 * * * *"
                timeout: 15
        """)
        import subprocess, sys
        result = subprocess.run(
            [sys.executable, "cli.py", "config", "validate", "--config", path],
            capture_output=True,
            text=True,
            cwd="/Users/rajdjagirdar/.oat/wts/information-bot/brave-dolphin",
        )
        assert result.returncode == 0
        assert "valid" in result.stdout.lower()

    def test_invalid_config_exits_nonzero(self, tmp_path):
        path = _write_yaml(tmp_path, """
            collectors:
              hn:
                enabled: true
                schedule: "NOT_A_CRON"
                timeout: 15
        """)
        import subprocess, sys
        result = subprocess.run(
            [sys.executable, "cli.py", "config", "validate", "--config", path],
            capture_output=True,
            text=True,
            cwd="/Users/rajdjagirdar/.oat/wts/information-bot/brave-dolphin",
        )
        assert result.returncode != 0
        assert "error" in result.stderr.lower() or "invalid" in result.stderr.lower()

    def test_missing_file_exits_nonzero(self):
        import subprocess, sys
        result = subprocess.run(
            [sys.executable, "cli.py", "config", "validate", "--config", "/tmp/definitely_no_config_xyz.yaml"],
            capture_output=True,
            text=True,
            cwd="/Users/rajdjagirdar/.oat/wts/information-bot/brave-dolphin",
        )
        assert result.returncode != 0

    def test_validate_shows_collector_details(self, tmp_path):
        path = _write_yaml(tmp_path, """
            collectors:
              hn:
                enabled: true
                schedule: "0 * * * *"
                timeout: 15
                max_concurrent_runs: 2
                jitter_seconds: 30
        """)
        import subprocess, sys
        result = subprocess.run(
            [sys.executable, "cli.py", "config", "validate", "--config", path],
            capture_output=True,
            text=True,
            cwd="/Users/rajdjagirdar/.oat/wts/information-bot/brave-dolphin",
        )
        assert result.returncode == 0
        assert "hn" in result.stdout


# ---------------------------------------------------------------------------
# CLI: config schema
# ---------------------------------------------------------------------------

class TestCLIConfigSchema:
    def test_schema_command_creates_file(self, tmp_path):
        import subprocess, sys
        output_path = str(tmp_path / "out.schema.json")
        result = subprocess.run(
            [sys.executable, "cli.py", "config", "schema", "--output", output_path],
            capture_output=True,
            text=True,
            cwd="/Users/rajdjagirdar/.oat/wts/information-bot/brave-dolphin",
        )
        assert result.returncode == 0
        assert os.path.exists(output_path)
        with open(output_path) as f:
            schema = json.load(f)
        assert "properties" in schema

    def test_schema_file_is_valid_json_schema(self, tmp_path):
        import subprocess, sys
        output_path = str(tmp_path / "schema.json")
        subprocess.run(
            [sys.executable, "cli.py", "config", "schema", "--output", output_path],
            capture_output=True,
            text=True,
            cwd="/Users/rajdjagirdar/.oat/wts/information-bot/brave-dolphin",
        )
        with open(output_path) as f:
            schema = json.load(f)
        assert schema.get("$schema") is not None
        assert schema.get("type") == "object"

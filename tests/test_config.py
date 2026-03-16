"""
Tests for config/config.py

Covers:
- Default config loading (no file)
- Valid YAML parsing
- Per-collector fields (enabled, schedule, timeout)
- Validation errors with clear messages
- Missing/malformed YAML
- get_enabled_collectors()
"""

import os
import tempfile
import textwrap

import pytest
import yaml

from config.config import (
    BotConfig,
    CollectorConfig,
    ConfigError,
    LoggingConfig,
    load_config,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _write_yaml(tmp_path, content: str) -> str:
    p = tmp_path / "config.yaml"
    p.write_text(textwrap.dedent(content))
    return str(p)


# ---------------------------------------------------------------------------
# Default config
# ---------------------------------------------------------------------------

class TestDefaultConfig:
    def test_load_no_file_returns_defaults(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        config = load_config()
        assert config.database_path == "data/information_bot.db"
        assert config.logging.level == "INFO"
        assert config.logging.json_format is True
        assert config.collectors == {}

    def test_explicit_nonexistent_path_raises(self):
        with pytest.raises(FileNotFoundError, match="not found"):
            load_config("/tmp/definitely_does_not_exist_xyz.yaml")


# ---------------------------------------------------------------------------
# Valid YAML parsing
# ---------------------------------------------------------------------------

class TestValidParsing:
    def test_full_config(self, tmp_path):
        path = _write_yaml(tmp_path, """
            database:
              path: /data/mybot.db
            logging:
              level: DEBUG
              file: logs/bot.log
              json_format: false
            collectors:
              hn:
                enabled: true
                schedule: "0 * * * *"
                timeout: 15
              github:
                enabled: false
                schedule: "0 */6 * * *"
                timeout: 30
        """)
        config = load_config(path)

        assert config.database_path == "/data/mybot.db"
        assert config.logging.level == "DEBUG"
        assert config.logging.file == "logs/bot.log"
        assert config.logging.json_format is False
        assert "hn" in config.collectors
        assert "github" in config.collectors

        hn = config.collectors["hn"]
        assert hn.enabled is True
        assert hn.schedule == "0 * * * *"
        assert hn.timeout == 15

        gh = config.collectors["github"]
        assert gh.enabled is False

    def test_minimal_config(self, tmp_path):
        path = _write_yaml(tmp_path, """
            database:
              path: data/bot.db
        """)
        config = load_config(path)
        assert config.database_path == "data/bot.db"
        assert config.collectors == {}

    def test_empty_file_returns_defaults(self, tmp_path):
        p = tmp_path / "config.yaml"
        p.write_text("")
        config = load_config(str(p))
        assert config.database_path == "data/information_bot.db"

    def test_collector_defaults(self, tmp_path):
        path = _write_yaml(tmp_path, """
            collectors:
              rss: {}
        """)
        config = load_config(path)
        rss = config.collectors["rss"]
        assert rss.enabled is True
        assert rss.schedule == "0 * * * *"
        assert rss.timeout == 30

    def test_get_enabled_collectors(self, tmp_path):
        path = _write_yaml(tmp_path, """
            collectors:
              hn:
                enabled: true
                schedule: "0 * * * *"
              github:
                enabled: false
                schedule: "0 */6 * * *"
              rss:
                enabled: true
                schedule: "*/30 * * * *"
        """)
        config = load_config(path)
        enabled = config.get_enabled_collectors()
        assert set(enabled.keys()) == {"hn", "rss"}

    def test_cron_every_minute(self, tmp_path):
        path = _write_yaml(tmp_path, """
            collectors:
              test:
                schedule: "* * * * *"
        """)
        config = load_config(path)
        assert config.collectors["test"].schedule == "* * * * *"

    def test_cron_with_step(self, tmp_path):
        path = _write_yaml(tmp_path, """
            collectors:
              test:
                schedule: "*/30 * * * *"
        """)
        config = load_config(path)
        assert config.collectors["test"].schedule == "*/30 * * * *"


# ---------------------------------------------------------------------------
# Logging config
# ---------------------------------------------------------------------------

class TestLoggingConfig:
    def test_valid_levels(self, tmp_path):
        for level in ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]:
            path = _write_yaml(tmp_path, f"""
                logging:
                  level: {level}
            """)
            config = load_config(path)
            assert config.logging.level == level

    def test_invalid_level_raises(self, tmp_path):
        path = _write_yaml(tmp_path, """
            logging:
              level: VERBOSE
        """)
        with pytest.raises(ConfigError, match="Invalid logging level"):
            load_config(path)

    def test_log_file_none_by_default(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        config = load_config()
        assert config.logging.file is None


# ---------------------------------------------------------------------------
# Validation errors
# ---------------------------------------------------------------------------

class TestValidationErrors:
    def test_invalid_cron_too_few_fields(self, tmp_path):
        path = _write_yaml(tmp_path, """
            collectors:
              bad:
                schedule: "* * * *"
        """)
        with pytest.raises(ConfigError, match="invalid cron expression"):
            load_config(path)

    def test_invalid_cron_empty_string(self, tmp_path):
        path = _write_yaml(tmp_path, """
            collectors:
              bad:
                schedule: ""
        """)
        with pytest.raises(ConfigError, match="invalid cron expression"):
            load_config(path)

    def test_invalid_timeout_zero(self, tmp_path):
        path = _write_yaml(tmp_path, """
            collectors:
              bad:
                schedule: "0 * * * *"
                timeout: 0
        """)
        with pytest.raises(ConfigError, match="timeout.*positive"):
            load_config(path)

    def test_invalid_timeout_negative(self, tmp_path):
        path = _write_yaml(tmp_path, """
            collectors:
              bad:
                schedule: "0 * * * *"
                timeout: -5
        """)
        with pytest.raises(ConfigError, match="timeout.*positive"):
            load_config(path)

    def test_invalid_timeout_string(self, tmp_path):
        path = _write_yaml(tmp_path, """
            collectors:
              bad:
                schedule: "0 * * * *"
                timeout: "fast"
        """)
        with pytest.raises(ConfigError, match="timeout"):
            load_config(path)

    def test_malformed_yaml_raises(self, tmp_path):
        p = tmp_path / "config.yaml"
        p.write_text("collectors: [invalid yaml :")
        with pytest.raises(ConfigError, match="Failed to parse"):
            load_config(str(p))

    def test_top_level_not_mapping_raises(self, tmp_path):
        p = tmp_path / "config.yaml"
        p.write_text("- item1\n- item2\n")
        with pytest.raises(ConfigError, match="mapping"):
            load_config(str(p))

    def test_error_message_includes_collector_name(self, tmp_path):
        path = _write_yaml(tmp_path, """
            collectors:
              myspecialcollector:
                schedule: "bad"
        """)
        with pytest.raises(ConfigError, match="myspecialcollector"):
            load_config(path)


# ---------------------------------------------------------------------------
# Dataclass direct validation
# ---------------------------------------------------------------------------

class TestCollectorConfigValidation:
    def test_valid(self):
        cfg = CollectorConfig(name="test", schedule="0 * * * *", timeout=30)
        cfg.validate()

    def test_invalid_cron(self):
        cfg = CollectorConfig(name="test", schedule="not-a-cron", timeout=30)
        with pytest.raises(ConfigError):
            cfg.validate()

    def test_invalid_timeout(self):
        cfg = CollectorConfig(name="test", schedule="0 * * * *", timeout=-1)
        with pytest.raises(ConfigError):
            cfg.validate()


class TestLoggingConfigValidation:
    def test_valid(self):
        cfg = LoggingConfig(level="INFO")
        cfg.validate()

    def test_invalid_level(self):
        cfg = LoggingConfig(level="TRACE")
        with pytest.raises(ConfigError):
            cfg.validate()

"""
Configuration System

Parses and validates config.yaml for the information-bot.

Supports:
- Database path configuration
- Per-collector schedules (cron expressions)
- Per-collector timeouts and enabled/disabled flags
- Per-collector concurrency limits (max_concurrent_runs)
- Per-collector jitter (jitter_seconds) to avoid thundering herd
- Logging configuration (level, file, JSON format)
- Clear validation error messages

Example config.yaml:
    database:
      path: data/information_bot.db

    logging:
      level: INFO
      file: logs/bot.log
      json_format: true

    collectors:
      github:
        enabled: true
        schedule: "0 */6 * * *"
        timeout: 30
        max_concurrent_runs: 1
        jitter_seconds: 0
      hn:
        enabled: true
        schedule: "0 * * * *"
        timeout: 15
        max_concurrent_runs: 1
        jitter_seconds: 30
"""

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Optional

import yaml

logger = logging.getLogger(__name__)

# Valid cron expression: 5 fields (min hour dom month dow)
_CRON_RE = re.compile(
    r"^"
    r"(\*|[0-9,\-\*/]+)\s+"   # minute
    r"(\*|[0-9,\-\*/]+)\s+"   # hour
    r"(\*|[0-9,\-\*/]+)\s+"   # day-of-month
    r"(\*|[0-9,\-\*/]+)\s+"   # month
    r"(\*|[0-9,\-\*/]+)"      # day-of-week
    r"$"
)

VALID_LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}


class ConfigError(ValueError):
    """Raised when configuration is invalid."""
    pass


@dataclass
class LoggingConfig:
    """Logging configuration."""
    level: str = "INFO"
    file: Optional[str] = None
    json_format: bool = True

    def validate(self) -> None:
        if self.level.upper() not in VALID_LOG_LEVELS:
            raise ConfigError(
                f"Invalid logging level '{self.level}'. "
                f"Must be one of: {', '.join(sorted(VALID_LOG_LEVELS))}"
            )


@dataclass
class CollectorConfig:
    """Per-collector configuration."""
    name: str
    enabled: bool = True
    schedule: str = "0 * * * *"
    timeout: int = 30
    max_concurrent_runs: int = 1
    jitter_seconds: int = 0
    extra: Dict = field(default_factory=dict)

    def validate(self) -> None:
        if not self.name or not isinstance(self.name, str):
            raise ConfigError("Collector name must be a non-empty string")

        if not isinstance(self.enabled, bool):
            raise ConfigError(
                f"Collector '{self.name}': 'enabled' must be a boolean, "
                f"got {type(self.enabled).__name__}"
            )

        if not _CRON_RE.match(self.schedule.strip()):
            raise ConfigError(
                f"Collector '{self.name}': invalid cron expression '{self.schedule}'. "
                "Expected 5-field cron (minute hour dom month dow), e.g. '0 * * * *'"
            )

        if not isinstance(self.timeout, int) or self.timeout <= 0:
            raise ConfigError(
                f"Collector '{self.name}': 'timeout' must be a positive integer, "
                f"got {self.timeout!r}"
            )

        if not isinstance(self.max_concurrent_runs, int) or self.max_concurrent_runs < 1:
            raise ConfigError(
                f"Collector '{self.name}': 'max_concurrent_runs' must be a positive integer, "
                f"got {self.max_concurrent_runs!r}"
            )

        if not isinstance(self.jitter_seconds, int) or self.jitter_seconds < 0:
            raise ConfigError(
                f"Collector '{self.name}': 'jitter_seconds' must be a non-negative integer, "
                f"got {self.jitter_seconds!r}"
            )


@dataclass
class BotConfig:
    """Top-level bot configuration."""
    database_path: str = "data/information_bot.db"
    logging: LoggingConfig = field(default_factory=LoggingConfig)
    collectors: Dict[str, CollectorConfig] = field(default_factory=dict)

    def validate(self) -> None:
        """Validate the entire configuration, raising ConfigError on first problem."""
        if not self.database_path or not isinstance(self.database_path, str):
            raise ConfigError("'database.path' must be a non-empty string")

        self.logging.validate()

        for name, collector in self.collectors.items():
            collector.validate()

    def get_enabled_collectors(self) -> Dict[str, "CollectorConfig"]:
        """Return only enabled collectors."""
        return {name: cfg for name, cfg in self.collectors.items() if cfg.enabled}


def _parse_logging(raw: dict) -> LoggingConfig:
    return LoggingConfig(
        level=raw.get("level", "INFO"),
        file=raw.get("file", None),
        json_format=raw.get("json_format", True),
    )


def _parse_collectors(raw: dict) -> Dict[str, CollectorConfig]:
    collectors: Dict[str, CollectorConfig] = {}
    for name, cfg in raw.items():
        if not isinstance(cfg, dict):
            raise ConfigError(
                f"Collector '{name}' config must be a mapping, got {type(cfg).__name__}"
            )
        known_keys = {"enabled", "schedule", "timeout", "max_concurrent_runs", "jitter_seconds"}
        extra = {k: v for k, v in cfg.items() if k not in known_keys}
        collectors[name] = CollectorConfig(
            name=name,
            enabled=cfg.get("enabled", True),
            schedule=cfg.get("schedule", "0 * * * *"),
            timeout=cfg.get("timeout", 30),
            max_concurrent_runs=cfg.get("max_concurrent_runs", 1),
            jitter_seconds=cfg.get("jitter_seconds", 0),
            extra=extra,
        )
    return collectors


def generate_schema() -> dict:
    """
    Generate a JSON Schema dict from the BotConfig dataclasses.

    Returns:
        A JSON Schema (draft-07) dict describing the config.yaml structure.
    """
    return {
        "$schema": "http://json-schema.org/draft-07/schema#",
        "title": "information-bot configuration",
        "description": "Configuration for the information-bot scheduler and collectors.",
        "type": "object",
        "properties": {
            "database": {
                "type": "object",
                "description": "Database settings.",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Path to the SQLite database file.",
                        "default": "data/information_bot.db",
                    }
                },
                "additionalProperties": False,
            },
            "logging": {
                "type": "object",
                "description": "Logging settings.",
                "properties": {
                    "level": {
                        "type": "string",
                        "description": "Log level.",
                        "enum": sorted(VALID_LOG_LEVELS),
                        "default": "INFO",
                    },
                    "file": {
                        "type": ["string", "null"],
                        "description": "Optional path to log file. Null = stderr only.",
                        "default": None,
                    },
                    "json_format": {
                        "type": "boolean",
                        "description": "Emit logs as JSON.",
                        "default": True,
                    },
                },
                "additionalProperties": False,
            },
            "collectors": {
                "type": "object",
                "description": "Per-collector configuration. Keys are collector names.",
                "additionalProperties": {
                    "type": "object",
                    "description": "Configuration for a single collector.",
                    "properties": {
                        "enabled": {
                            "type": "boolean",
                            "description": "Whether this collector is active.",
                            "default": True,
                        },
                        "schedule": {
                            "type": "string",
                            "description": "5-field cron expression (minute hour dom month dow).",
                            "default": "0 * * * *",
                            "examples": ["0 * * * *", "0 */6 * * *", "*/15 * * * *"],
                        },
                        "timeout": {
                            "type": "integer",
                            "description": "Maximum run time in seconds before the collector is considered timed out.",
                            "minimum": 1,
                            "default": 30,
                        },
                        "max_concurrent_runs": {
                            "type": "integer",
                            "description": "Maximum number of overlapping runs allowed. Set to 1 to prevent concurrent executions.",
                            "minimum": 1,
                            "default": 1,
                        },
                        "jitter_seconds": {
                            "type": "integer",
                            "description": "Random delay (0..jitter_seconds) added before each run to avoid thundering herd.",
                            "minimum": 0,
                            "default": 0,
                        },
                    },
                    "additionalProperties": True,
                },
            },
        },
        "additionalProperties": False,
    }


def load_config(path: Optional[str] = None) -> BotConfig:
    """
    Load and validate configuration from a YAML file.

    Args:
        path: Path to config.yaml. Defaults to 'config.yaml' in the current directory.
              If the file does not exist and no path is specified, returns defaults.

    Returns:
        Validated BotConfig instance.

    Raises:
        ConfigError: If the file cannot be parsed or fails validation.
        FileNotFoundError: If an explicit path is given but the file doesn't exist.
    """
    if path is None:
        default_path = Path("config.yaml")
        if not default_path.exists():
            logger.debug("config.yaml not found; using default configuration")
            config = BotConfig()
            config.validate()
            return config
        path = str(default_path)

    config_path = Path(path)
    if not config_path.exists():
        raise FileNotFoundError(f"Configuration file not found: {path}")

    try:
        with open(config_path, "r") as f:
            raw = yaml.safe_load(f) or {}
    except yaml.YAMLError as e:
        raise ConfigError(f"Failed to parse configuration file '{path}': {e}") from e

    if not isinstance(raw, dict):
        raise ConfigError(
            f"Configuration file '{path}' must contain a YAML mapping at top level"
        )

    # Database section
    db_section = raw.get("database", {}) or {}
    if not isinstance(db_section, dict):
        raise ConfigError("'database' must be a mapping")
    database_path = db_section.get("path", "data/information_bot.db")

    # Logging section
    log_section = raw.get("logging", {}) or {}
    if not isinstance(log_section, dict):
        raise ConfigError("'logging' must be a mapping")
    logging_config = _parse_logging(log_section)

    # Collectors section
    collectors_section = raw.get("collectors", {}) or {}
    if not isinstance(collectors_section, dict):
        raise ConfigError("'collectors' must be a mapping")
    collectors = _parse_collectors(collectors_section)

    config = BotConfig(
        database_path=database_path,
        logging=logging_config,
        collectors=collectors,
    )
    config.validate()
    return config

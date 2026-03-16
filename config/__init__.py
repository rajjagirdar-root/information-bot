"""
Config Module

Provides configuration loading and validation for the information-bot.
"""

from .config import BotConfig, CollectorConfig, LoggingConfig, load_config, ConfigError, generate_schema

__all__ = [
    "BotConfig",
    "CollectorConfig",
    "LoggingConfig",
    "load_config",
    "ConfigError",
    "generate_schema",
]

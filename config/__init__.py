"""
Config Module

Provides configuration loading and validation for the information-bot.
"""

from .config import BotConfig, CollectorConfig, LoggingConfig, load_config, ConfigError

__all__ = [
    "BotConfig",
    "CollectorConfig",
    "LoggingConfig",
    "load_config",
    "ConfigError",
]

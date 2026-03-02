"""
Collectors Package

Provides standardized data collection interfaces and implementations.
"""

from .base import BaseCollector, CollectionResult
from .github import GitHubTrendingCollector, TrendingRepo, fetch_trending
from .utils import (
    CollectorError,
    NetworkError,
    ParsingError,
    RateLimitError,
    create_session,
    retry_on_exception,
)

__all__ = [
    # Base interfaces
    "BaseCollector",
    "CollectionResult",
    # GitHub collector
    "GitHubTrendingCollector",
    "TrendingRepo",
    "fetch_trending",
    # Utilities and errors
    "CollectorError",
    "NetworkError",
    "ParsingError",
    "RateLimitError",
    "create_session",
    "retry_on_exception",
]

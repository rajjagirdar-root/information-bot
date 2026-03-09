"""
Collectors Module

This module provides the base collector interface and concrete collector implementations
for various data sources.

Base Classes:
    - BaseCollector: Abstract base class that all collectors must inherit from
    - CollectorResult: Standard output format for collector runs
    - CollectorError, FetchError, ParseError: Exception hierarchy for collector errors

Usage:
    from collectors.base import BaseCollector, CollectorResult
    from collectors.github import GitHubTrendingCollector
    from collectors.hn import HackerNewsCollector
    from collectors.rss import RSSCollector
"""

from collectors.base import (
    BaseCollector,
    CollectorError,
    CollectorResult,
    FetchError,
    ParseError,
)
from collectors.rss import RSSCollector

__all__ = [
    "BaseCollector",
    "CollectorResult",
    "CollectorError",
    "FetchError",
    "ParseError",
    "RSSCollector",
]

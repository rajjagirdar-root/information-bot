"""
Terminal Dashboard (TUI) for information-bot.

Provides a live-updating terminal dashboard for orchestrating collectors
and monitoring system health.
"""

from .tui import Dashboard, DashboardState, CollectorJobState, CollectorStatus

__all__ = [
    "Dashboard",
    "DashboardState",
    "CollectorJobState",
    "CollectorStatus",
]

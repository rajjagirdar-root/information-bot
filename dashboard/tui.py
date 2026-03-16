"""
Terminal Dashboard (TUI) for information-bot.

Provides a live-updating terminal dashboard built with Rich for orchestrating
collectors and monitoring system health.

Usage:
    dashboard = Dashboard()
    dashboard.run()           # blocking, runs until user quits
"""

import sys
import threading
import time
from datetime import datetime
from typing import Any, Dict, List, Optional

from rich import box
from rich.align import Align
from rich.columns import Columns
from rich.console import Console
from rich.layout import Layout
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from rich.prompt import Prompt

from dashboard.state import (
    CollectorJobState,
    CollectorStatus,
    DashboardState,
    DLQSnapshot,
    HealthSnapshot,
    LogEntry,
    MetricSnapshot,
)

_STATUS_COLORS: Dict[str, str] = {
    "idle": "dim",
    "running": "green",
    "queued": "yellow",
    "paused": "cyan",
    "failed": "red",
    "success": "bright_green",
    "healthy": "green",
    "degraded": "yellow",
    "unhealthy": "red",
    "unknown": "dim",
}

_STATUS_ICONS: Dict[str, str] = {
    "idle": "○",
    "running": "●",
    "queued": "◎",
    "paused": "⏸",
    "failed": "✗",
    "success": "✓",
    "healthy": "✓",
    "degraded": "⚠",
    "unhealthy": "✗",
    "unknown": "?",
}

_LEVEL_COLORS: Dict[str, str] = {
    "DEBUG": "dim",
    "INFO": "cyan",
    "WARNING": "yellow",
    "ERROR": "red",
    "CRITICAL": "bright_red",
}


def _format_duration(ms: Optional[float]) -> str:
    if ms is None:
        return "-"
    if ms < 1000:
        return f"{ms:.0f}ms"
    return f"{ms/1000:.1f}s"


def _format_uptime(seconds: float) -> str:
    if seconds < 60:
        return f"{int(seconds)}s"
    if seconds < 3600:
        return f"{int(seconds//60)}m {int(seconds%60)}s"
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    return f"{hours}h {minutes}m"


def _status_text(status: str) -> Text:
    color = _STATUS_COLORS.get(status, "white")
    icon = _STATUS_ICONS.get(status, "?")
    return Text(f"{icon} {status}", style=color)


def render_jobs_panel(jobs: List[CollectorJobState]) -> Panel:
    """Render the active collector jobs panel."""
    table = Table(
        box=box.SIMPLE_HEAD,
        expand=True,
        show_header=True,
        header_style="bold bright_white",
        padding=(0, 1),
    )
    table.add_column("Collector", style="bold", min_width=12)
    table.add_column("Status", min_width=12)
    table.add_column("Runs", justify="right", min_width=5)
    table.add_column("Items", justify="right", min_width=7)
    table.add_column("Errors", justify="right", min_width=6)
    table.add_column("Last Run", min_width=20)
    table.add_column("Duration", min_width=8)

    if not jobs:
        table.add_row(
            Text("No collectors registered", style="dim"),
            "", "", "", "", "", "",
        )
    else:
        for job in sorted(jobs, key=lambda j: j.name):
            status_val = job.status.value
            color = _STATUS_COLORS.get(status_val, "white")
            icon = _STATUS_ICONS.get(status_val, "?")

            last_run = "-"
            if job.last_run:
                try:
                    dt = datetime.fromisoformat(job.last_run.rstrip("Z"))
                    last_run = dt.strftime("%Y-%m-%d %H:%M:%S")
                except Exception:
                    last_run = job.last_run[:19]

            error_style = "red" if job.error_count > 0 else "dim"

            table.add_row(
                Text(job.name, style="bold"),
                Text(f"{icon} {status_val}", style=color),
                Text(str(job.run_count), style="dim"),
                Text(str(job.items_collected), style="cyan"),
                Text(str(job.error_count), style=error_style),
                Text(last_run, style="dim"),
                Text(_format_duration(job.duration_ms), style="dim"),
            )

    return Panel(table, title="[bold]Collector Jobs[/bold]", border_style="blue")


def render_metrics_panel(metrics: Optional[MetricSnapshot]) -> Panel:
    """Render real-time metrics panel."""
    if metrics is None:
        return Panel(
            Text("Waiting for metrics…", style="dim"),
            title="[bold]Metrics[/bold]",
            border_style="magenta",
        )

    grid = Table.grid(expand=True, padding=(0, 2))
    grid.add_column(justify="left", min_width=20)
    grid.add_column(justify="left", min_width=20)

    grid.add_row(
        Text("Uptime", style="dim"),
        Text(_format_uptime(metrics.uptime_seconds), style="bright_white"),
    )
    grid.add_row(
        Text("Items Collected", style="dim"),
        Text(str(metrics.total_items_collected), style="cyan bold"),
    )
    grid.add_row(
        Text("Total Errors", style="dim"),
        Text(
            str(metrics.total_errors),
            style="red bold" if metrics.total_errors > 0 else "dim",
        ),
    )
    grid.add_row(
        Text("Error Rate", style="dim"),
        Text(
            f"{metrics.error_rate:.1f}%",
            style="red" if metrics.error_rate > 10 else "green",
        ),
    )
    grid.add_row(
        Text("Throughput", style="dim"),
        Text(f"{metrics.throughput_per_min:.1f} items/min", style="bright_green"),
    )
    grid.add_row(
        Text("Active Collectors", style="dim"),
        Text(str(metrics.active_collectors), style="yellow"),
    )

    return Panel(grid, title="[bold]Real-time Metrics[/bold]", border_style="magenta")


def render_health_panel(health: Optional[HealthSnapshot]) -> Panel:
    """Render health status per collector panel."""
    if health is None:
        return Panel(
            Text("Waiting for health data…", style="dim"),
            title="[bold]Health Status[/bold]",
            border_style="green",
        )

    overall_color = _STATUS_COLORS.get(health.overall_status, "dim")
    overall_icon = _STATUS_ICONS.get(health.overall_status, "?")

    table = Table(
        box=box.SIMPLE_HEAD,
        expand=True,
        show_header=True,
        header_style="bold bright_white",
        padding=(0, 1),
    )
    table.add_column("Check", min_width=15)
    table.add_column("Status", min_width=12)
    table.add_column("Message", min_width=30)
    table.add_column("Latency", justify="right", min_width=8)

    if not health.checks:
        table.add_row(
            Text("No checks registered", style="dim"),
            "", "", "",
        )
    else:
        for check in health.checks:
            status = check.get("status", "unknown")
            color = _STATUS_COLORS.get(status, "dim")
            icon = _STATUS_ICONS.get(status, "?")
            duration = check.get("duration_ms")
            table.add_row(
                Text(check.get("name", ""), style="bold"),
                Text(f"{icon} {status}", style=color),
                Text(check.get("message", "")[:50], style="dim"),
                Text(_format_duration(duration), style="dim"),
            )

    header = Text(
        f"{overall_icon} Overall: {health.overall_status}",
        style=f"bold {overall_color}",
    )

    return Panel(
        table,
        title=f"[bold]Health Status[/bold]  {header.markup}",
        border_style="green",
    )


def render_dlq_panel(dlq: Optional[DLQSnapshot]) -> Panel:
    """Render DLQ size and recent failures panel."""
    if dlq is None:
        return Panel(
            Text("DLQ not configured", style="dim"),
            title="[bold]Dead Letter Queue[/bold]",
            border_style="red",
        )

    size_style = "red bold" if dlq.size > 0 else "dim"
    size_text = Text(f"Size: {dlq.size} items", style=size_style)

    if not dlq.recent_failures:
        content: Any = size_text
    else:
        table = Table(
            box=box.SIMPLE_HEAD,
            expand=True,
            show_header=True,
            header_style="bold bright_white",
            padding=(0, 1),
        )
        table.add_column("Source", min_width=10)
        table.add_column("Error Type", min_width=15)
        table.add_column("Reason", min_width=30)
        table.add_column("Retries", justify="right", min_width=7)
        table.add_column("Time", min_width=10)

        for failure in dlq.recent_failures[:8]:
            try:
                dt = datetime.fromisoformat(failure.get("timestamp", "").rstrip("Z"))
                ts = dt.strftime("%H:%M:%S")
            except Exception:
                ts = ""
            table.add_row(
                Text(failure.get("source", "?"), style="bold"),
                Text(failure.get("error_type", "?"), style="yellow"),
                Text(failure.get("reason", "")[:40], style="dim"),
                Text(str(failure.get("retry_count", 0)), style="dim"),
                Text(ts, style="dim"),
            )

        from rich.console import Group
        content = Group(size_text, table)

    return Panel(content, title="[bold]Dead Letter Queue[/bold]", border_style="red")


def render_log_panel(entries: List[LogEntry]) -> Panel:
    """Render recent log tail panel."""
    table = Table(
        box=None,
        expand=True,
        show_header=False,
        padding=(0, 1),
    )
    table.add_column("Time", min_width=8, style="dim")
    table.add_column("Level", min_width=8)
    table.add_column("Message", ratio=1)

    if not entries:
        table.add_row("", "", Text("No log entries yet…", style="dim"))
    else:
        for entry in entries[-15:]:
            level_color = _LEVEL_COLORS.get(entry.level, "white")
            table.add_row(
                Text(entry.timestamp, style="dim"),
                Text(entry.level[:7], style=level_color),
                Text(entry.message[:120], style="dim"),
            )

    return Panel(table, title="[bold]Log Tail[/bold]", border_style="bright_black")


def render_controls_footer(selected_collector: Optional[str] = None) -> Panel:
    """Render the keyboard controls footer."""
    controls = [
        ("[bold cyan]s[/bold cyan]", "Start"),
        ("[bold yellow]p[/bold yellow]", "Pause"),
        ("[bold red]x[/bold red]", "Stop"),
        ("[bold green]r[/bold green]", "Run Now"),
        ("[bold magenta]d[/bold magenta]", "DLQ Retry"),
        ("[bold white]c[/bold white]", "Clear DLQ"),
        ("[bold dim]q[/bold dim]", "Quit"),
    ]
    parts = [f"{key}:{label}" for key, label in controls]
    if selected_collector:
        parts.insert(0, f"[bold]Selected:[/bold] [cyan]{selected_collector}[/cyan]")
    text = Text("  ").join(Text.from_markup(p) for p in parts)
    return Panel(Align.center(text), style="dim", border_style="bright_black")


def build_layout() -> Layout:
    """Build the dashboard layout structure."""
    layout = Layout(name="root")

    layout.split_column(
        Layout(name="header", size=3),
        Layout(name="body"),
        Layout(name="footer", size=3),
    )

    layout["body"].split_row(
        Layout(name="left", ratio=3),
        Layout(name="right", ratio=2),
    )

    layout["left"].split_column(
        Layout(name="jobs", ratio=2),
        Layout(name="metrics", ratio=1),
    )

    layout["right"].split_column(
        Layout(name="health", ratio=2),
        Layout(name="dlq", ratio=1),
        Layout(name="logs", ratio=2),
    )

    return layout


def render_header(paused: bool = False) -> Panel:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    status = "[bold red]PAUSED[/bold red]" if paused else "[bold green]LIVE[/bold green]"
    title = Text.from_markup(
        f"[bold bright_white]⚡ Information Bot Dashboard[/bold bright_white]  "
        f"{status}  [dim]{now}[/dim]"
    )
    return Panel(Align.center(title), style="bold blue", border_style="blue")


class Dashboard:
    """
    Live-updating terminal dashboard for information-bot.

    Runs in its own thread/event loop, non-blocking relative to collectors.

    Usage:
        dashboard = Dashboard()
        dashboard.run()           # blocks until 'q' pressed or stop() called

        # Or run non-blocking:
        dashboard.start()         # starts background thread
        # ... do other work ...
        dashboard.stop()
    """

    REFRESH_RATE = 2.0

    def __init__(self, dlq=None, refresh_interval: float = REFRESH_RATE):
        self._state = DashboardState(
            refresh_interval=refresh_interval,
            dlq=dlq,
        )
        self._console = Console()
        self._paused = False
        self._stop_event = threading.Event()
        self._selected_idx = 0
        self._thread: Optional[threading.Thread] = None
        self._status_message: Optional[str] = None
        self._status_message_time: float = 0.0

    @property
    def state(self) -> DashboardState:
        return self._state

    def _get_selected_collector(self) -> Optional[str]:
        jobs = self._state.get_collector_jobs()
        if not jobs:
            return None
        idx = self._selected_idx % len(jobs)
        return sorted(jobs, key=lambda j: j.name)[idx].name

    def _set_status(self, msg: str) -> None:
        self._status_message = msg
        self._status_message_time = time.time()

    def _render(self) -> Layout:
        layout = build_layout()
        layout["header"].update(render_header(paused=self._paused))

        jobs = self._state.get_collector_jobs()
        metrics = self._state.get_metrics()
        dlq_state = self._state.get_dlq_state()
        health = self._state.get_health()
        logs = self._state.get_log_tail(15)

        layout["jobs"].update(render_jobs_panel(jobs))
        layout["metrics"].update(render_metrics_panel(metrics))
        layout["health"].update(render_health_panel(health))
        layout["dlq"].update(render_dlq_panel(dlq_state))
        layout["logs"].update(render_log_panel(logs))

        selected = self._get_selected_collector()
        footer_text = self._status_message if (
            self._status_message
            and time.time() - self._status_message_time < 3.0
        ) else None

        if footer_text:
            layout["footer"].update(
                Panel(
                    Align.center(Text(footer_text, style="bright_yellow")),
                    border_style="yellow",
                )
            )
        else:
            layout["footer"].update(render_controls_footer(selected))

        return layout

    def run(self) -> None:
        """Run the dashboard in blocking mode (blocks until 'q' or stop())."""
        self._state.start()
        try:
            self._interactive_loop()
        finally:
            self._state.stop()

    def _interactive_loop(self) -> None:
        """Main interactive loop with keyboard input."""
        import sys

        try:
            import tty
            import termios
            _has_tty = True
        except ImportError:
            _has_tty = False

        with Live(
            self._render(),
            console=self._console,
            refresh_per_second=1,
            screen=True,
        ) as live:
            if _has_tty and sys.stdin.isatty():
                self._run_with_keyboard(live)
            else:
                self._run_without_keyboard(live)

    def _run_with_keyboard(self, live: "Live") -> None:
        """Run with keyboard input handling."""
        import tty
        import termios
        import select
        import sys

        fd = sys.stdin.fileno()
        old_settings = termios.tcgetattr(fd)
        try:
            tty.setraw(fd)
            while not self._stop_event.is_set():
                if not self._paused:
                    live.update(self._render())

                r, _, _ = select.select([sys.stdin], [], [], 0.5)
                if r:
                    ch = sys.stdin.read(1)
                    if ch == "q":
                        break
                    self._handle_key(ch)
                    live.update(self._render())
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)

    def _run_without_keyboard(self, live: "Live") -> None:
        """Run in non-interactive mode (auto-refresh only)."""
        while not self._stop_event.is_set():
            live.update(self._render())
            self._stop_event.wait(self.REFRESH_RATE)

    def _handle_key(self, ch: str) -> None:
        """Handle a single keypress."""
        selected = self._get_selected_collector()
        jobs = self._state.get_collector_jobs()

        if ch == " ":
            self._paused = not self._paused
            self._set_status("Paused" if self._paused else "Resumed")

        elif ch == "j" or ch == "\x1b[B":
            if jobs:
                self._selected_idx = (self._selected_idx + 1) % len(jobs)

        elif ch == "k" or ch == "\x1b[A":
            if jobs:
                self._selected_idx = (self._selected_idx - 1) % len(jobs)

        elif ch == "s" and selected:
            if self._state.start_collector(selected):
                self._set_status(f"Started {selected}")
            else:
                self._set_status(f"Could not start {selected}")

        elif ch == "p" and selected:
            job = next((j for j in jobs if j.name == selected), None)
            if job and job.status == CollectorStatus.PAUSED:
                if self._state.resume_collector(selected):
                    self._set_status(f"Resumed {selected}")
            else:
                if self._state.pause_collector(selected):
                    self._set_status(f"Paused {selected}")
                else:
                    self._set_status(f"Could not pause {selected}")

        elif ch == "x" and selected:
            if self._state.stop_collector(selected):
                self._set_status(f"Stopped {selected}")
            else:
                self._set_status(f"Could not stop {selected}")

        elif ch == "r" and selected:
            if self._state.trigger_manual_run(selected):
                self._set_status(f"Manual run triggered for {selected}")
            else:
                self._set_status(f"Could not trigger run for {selected}")

        elif ch == "d":
            dlq = self._state.get_dlq_state()
            if dlq and dlq.recent_failures:
                item_id = dlq.recent_failures[0]["id"]
                result = self._state.retry_dlq_item(item_id)
                if result is not None:
                    self._set_status(f"Retrying DLQ item {item_id[:8]}…")
                else:
                    self._set_status("DLQ retry failed or max retries exceeded")
            else:
                self._set_status("No DLQ items to retry")

        elif ch == "c":
            cleared = self._state.clear_dlq()
            self._set_status(f"Cleared {cleared} DLQ items")

        elif ch == "f":
            self._state.force_refresh()
            self._set_status("Refreshed")

    def start(self) -> None:
        """Start the dashboard in a background thread (non-blocking)."""
        self._stop_event.clear()
        self._state.start()
        self._thread = threading.Thread(
            target=self._background_loop,
            name="dashboard-tui",
            daemon=True,
        )
        self._thread.start()

    def _background_loop(self) -> None:
        """Background rendering loop (no keyboard input)."""
        with Live(
            self._render(),
            console=self._console,
            refresh_per_second=1,
            screen=True,
        ) as live:
            while not self._stop_event.is_set():
                live.update(self._render())
                self._stop_event.wait(self.REFRESH_RATE)

    def stop(self) -> None:
        """Stop a background dashboard thread."""
        self._stop_event.set()
        self._state.stop()
        if self._thread:
            self._thread.join(timeout=5.0)

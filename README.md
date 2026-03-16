# Information Bot

A lightweight, extensible data collection bot with built-in observability features.

## Features

- **Extensible Collectors**: RSS, GitHub Trending, Hacker News, and more
- **Structured Logging**: JSON-formatted logs with contextual metadata
- **Metrics Collection**: Prometheus-compatible metrics (counters, gauges, histograms)
- **Health Checks**: Liveness and readiness endpoints for orchestration
- **Production Ready**: Thread-safe, tested, and documented

## Quick Start

```bash
# Install dependencies
pip install -r requirements.txt

# Run a collector
python test_rss.py

# Run with observability
python examples/integration_example.py

# Launch the terminal dashboard
python cli.py dashboard

# Run tests
pytest tests/ -v
```

## Project Structure

```
├── collectors/          # Data collectors
│   ├── base.py         # Base collector interface
│   ├── rss.py          # RSS feed collector
│   ├── github.py       # GitHub trending collector
│   ├── hn.py           # Hacker News collector
│   └── utils.py        # Shared utilities
├── observability/       # Observability module
│   ├── logger.py       # Structured JSON logging
│   ├── metrics.py      # Metrics collection
│   └── health.py       # Health checks
├── docs/               # Documentation
│   ├── OBSERVABILITY.md  # Observability guide
│   ├── DEPLOYMENT.md     # Deployment guide
│   └── MONITORING.md     # Monitoring guide
├── dashboard/          # Terminal dashboard (TUI)
│   ├── tui.py          # Rich-based dashboard renderer
│   ├── state.py        # State management & data aggregation
│   └── dispatcher_stub.py  # Dispatcher stub interface
├── examples/           # Example scripts
├── tests/              # Test suite
└── requirements.txt    # Python dependencies
```

## Documentation

- [Observability Guide](docs/OBSERVABILITY.md) - Logging, metrics, and health checks
- [Deployment Guide](docs/DEPLOYMENT.md) - Docker and Kubernetes deployment
- [Monitoring Guide](docs/MONITORING.md) - Prometheus alerts and Grafana dashboards
- [PRD](PRD.md) - Product requirements document

## Testing

```bash
# Run all tests
pytest tests/ -v

# Run with coverage
pytest tests/ --cov=observability --cov-report=html

# Run specific test file
pytest tests/test_logging.py -v
```

## Examples

```bash
# Structured logging
python examples/logging_example.py

# Metrics collection
python examples/metrics_example.py

# Health checks
python examples/health_example.py

# Full integration
python examples/integration_example.py
```

## Terminal Dashboard (TUI)

A live-updating terminal dashboard for orchestrating collectors and monitoring system health.

### Launch

```bash
# Start the dashboard (blocking)
python cli.py dashboard

# With an in-memory Dead Letter Queue enabled
python cli.py dashboard --with-dlq

# Custom refresh interval (seconds)
python cli.py dashboard --refresh 1.0
```

### Dashboard Panels

| Panel | Description |
|-------|-------------|
| **Collector Jobs** | Active jobs with status (running/queued/paused/failed), item counts, error counts, last run time, and duration |
| **Real-time Metrics** | Items collected, error rate, throughput (items/min), active collectors, uptime |
| **Health Status** | Per-check health results (system resources, custom checks) with latency |
| **Dead Letter Queue** | DLQ size and recent failures with source, error type, and retry count |
| **Log Tail** | Rolling tail of the last 15 log entries with timestamp and level |

### Keyboard Controls

| Key | Action |
|-----|--------|
| `j` / `k` | Select next / previous collector |
| `s` | Start selected collector |
| `p` | Pause / resume selected collector |
| `x` | Stop selected collector |
| `r` | Trigger manual run for selected collector |
| `d` | Retry oldest DLQ item |
| `c` | Clear all DLQ items |
| `f` | Force immediate refresh |
| `Space` | Pause / resume display updates |
| `q` | Quit dashboard |

### Architecture

```
dashboard/
├── __init__.py          # Public API
├── tui.py               # Rich-based rendering + Dashboard class
├── state.py             # DashboardState: data aggregation, orchestration controls
└── dispatcher_stub.py   # Dispatcher stub (replaced when dispatcher PR merges)
```

- **Non-blocking**: The dashboard state poller runs in its own daemon thread.
- **Observability integration**: Reads from `observability/metrics.py`, `observability/health.py`, and captures logs via a `logging.Handler`.
- **Dispatcher integration**: Uses `dashboard/dispatcher_stub.py` which mirrors the real dispatcher interface. Drop-in replacement when `collectors/dispatcher.py` is merged.
- **Testable**: All non-UI logic (`DashboardState`, `DispatcherStub`, render helpers) is covered by `tests/test_dashboard.py`.

## License

MIT

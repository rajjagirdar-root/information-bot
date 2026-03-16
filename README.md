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

## License

MIT

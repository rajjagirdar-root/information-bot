# Information Bot

A lightweight, extensible data collection bot with built-in observability features and an HTTP API layer.

## Features

- **Extensible Collectors**: RSS, GitHub Trending, Hacker News, and more
- **Structured Logging**: JSON-formatted logs with contextual metadata
- **Metrics Collection**: Prometheus-compatible metrics (counters, gauges, histograms)
- **Health Checks**: Liveness and readiness endpoints for orchestration
- **HTTP API**: FastAPI-based management API (health, metrics, DLQ, collectors)
- **Production Ready**: Thread-safe, tested, and documented

## Quick Start

```bash
# Install dependencies
pip install -r requirements.txt

# Run a collector
python test_rss.py

# Run with observability
python examples/integration_example.py

# Start the HTTP API server (default port 8080)
python cli.py serve

# Run tests
pytest tests/ -v
```

## Project Structure

```
├── api/                 # HTTP API layer
│   ├── __init__.py
│   └── server.py        # FastAPI app + APIServer background thread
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

## HTTP API

### Starting the Server

```bash
# Default port 8080
python cli.py serve

# Custom host/port
python cli.py serve --host 127.0.0.1 --port 9090

# Port from config.yaml (api.port key)
python cli.py serve --config config.yaml
```

The server runs as a **non-blocking background thread** alongside the scheduler.

### Endpoints

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/health` | Liveness probe — always 200 while the process is alive |
| `GET` | `/ready` | Readiness probe — runs all registered health checks (503 if unhealthy) |
| `GET` | `/metrics` | Prometheus text-format metrics export |
| `GET` | `/status` | Scheduler + collector status overview (JSON) |
| `GET` | `/collectors` | List all registered collectors and their last run info |
| `POST` | `/collectors/{name}/run` | Trigger a manual collector run |
| `GET` | `/dlq` | DLQ contents and statistics |
| `POST` | `/dlq/{id}/retry` | Retry a specific DLQ item |
| `DELETE` | `/dlq` | Clear DLQ (all items, or those older than N days) |
| `GET` | `/docs` | Interactive Swagger UI |

### Example Requests

```bash
# Liveness check
curl http://localhost:8080/health

# Readiness (runs all registered health checks)
curl http://localhost:8080/ready

# Prometheus metrics
curl http://localhost:8080/metrics

# Scheduler + collector overview
curl http://localhost:8080/status

# List collectors
curl http://localhost:8080/collectors

# Trigger a manual run
curl -X POST http://localhost:8080/collectors/rss/run

# View DLQ (with optional filters)
curl "http://localhost:8080/dlq?limit=50&source=rss"

# Retry a DLQ item
curl -X POST http://localhost:8080/dlq/ITEM_ID/retry

# Clear all DLQ items
curl -X DELETE http://localhost:8080/dlq

# Clear DLQ items older than 7 days
curl -X DELETE "http://localhost:8080/dlq?older_than_days=7"
```

### Security

- **Input validation**: all path and query parameters are validated (length, pattern, range).
- **Rate limiting**: POST endpoints are rate-limited to 10 requests per IP per 60 seconds (HTTP 429 on excess).
- **No sensitive data**: raw item payloads are excluded from DLQ list responses.

### Programmatic Usage

```python
from api.server import APIServer, set_dlq, register_collector, set_scheduler_status
from collectors.dlq import FileDLQ

# Wire up your DLQ
set_dlq(FileDLQ("/var/log/dlq"))

# Register collectors
from collectors.rss import RSSCollector
register_collector("rss", RSSCollector)

# Publish scheduler status
set_scheduler_status({"running": True, "next_run": "2024-01-01T00:00:00Z"})

# Start non-blocking server
server = APIServer(host="0.0.0.0", port=8080)
server.start()

# … main loop …

server.stop()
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

# Run API tests only
pytest tests/test_api.py -v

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

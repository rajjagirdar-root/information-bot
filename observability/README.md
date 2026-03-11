# Observability Module

Production-ready observability for the information-bot data collection system.

## Features

- **Structured JSON Logging**: Machine-parsable logs with contextual metadata
- **Metrics Collection**: Thread-safe counters, gauges, and histograms
- **Health Checks**: Liveness and readiness endpoints
- **Prometheus Integration**: Native Prometheus metrics export
- **Zero External Dependencies**: Pure Python implementation

## Quick Start

```python
from observability import (
    configure_logging,
    get_logger,
    get_metrics_collector,
    get_health_checker
)

# 1. Configure logging
configure_logging(level="INFO", json_format=True)

# 2. Get a logger
logger = get_logger(__name__, service="my-service")
logger.info("Application started", extra={"version": "1.0.0"})

# 3. Track metrics
metrics = get_metrics_collector()
metrics.counter("requests_total").inc()
metrics.gauge("active_connections").set(10)
metrics.histogram("request_duration_seconds").observe(0.123)

# 4. Set up health checks
health = get_health_checker()
# Health checks available at /health/live and /health/ready
```

## Documentation

- [Observability Guide](../docs/OBSERVABILITY.md) - Complete usage guide
- [Deployment Guide](../docs/DEPLOYMENT.md) - Production deployment instructions

## Examples

Run the example scripts to see features in action:

```bash
# Logging examples
python examples/logging_example.py

# Metrics examples
python examples/metrics_example.py

# Health check examples
python examples/health_example.py

# Full integration
python examples/integration_example.py
```

## Testing

Run the test suite:

```bash
pytest tests/test_logging.py -v
pytest tests/test_metrics.py -v
pytest tests/test_health.py -v

# Run all tests with coverage
pytest tests/ --cov=observability --cov-report=html
```

## Module Structure

```
observability/
├── __init__.py          # Public API
├── logger.py            # Structured logging
├── metrics.py           # Metrics collection
├── health.py            # Health checks
└── README.md            # This file
```

## API Overview

### Logging

```python
from observability import configure_logging, get_logger

configure_logging(level="INFO", json_format=True, log_file="app.log")
logger = get_logger(__name__, service="api", region="us-east-1")

logger.info("Processing request", extra={"user_id": 123, "endpoint": "/api/data"})
logger.error("Request failed", extra={"error": str(e)}, exc_info=True)
```

### Metrics

```python
from observability import get_metrics_collector

metrics = get_metrics_collector()

# Counters (always increasing)
metrics.counter("api_requests_total", labels={"method": "GET"}).inc()

# Gauges (can go up or down)
metrics.gauge("active_connections").set(42)
metrics.gauge("queue_size").inc()

# Histograms (track distributions)
metrics.histogram("response_time_seconds").observe(0.234)

# Export for Prometheus
prometheus_text = metrics.export_prometheus()

# Export as JSON
all_metrics = metrics.get_all_metrics()
```

### Health Checks

```python
from observability import get_health_checker
from observability.health import HealthCheckResult, HealthStatus

health = get_health_checker()

# Register custom check
def check_database():
    try:
        db.ping()
        return HealthCheckResult(
            name="database",
            status=HealthStatus.HEALTHY,
            message="Database OK"
        )
    except Exception as e:
        return HealthCheckResult(
            name="database",
            status=HealthStatus.UNHEALTHY,
            message=f"Database error: {e}"
        )

health.register_check("database", check_database)

# Check health
system_health = health.check_health()
print(system_health.to_dict())

# Liveness probe
liveness = health.liveness()  # Always healthy if running

# Readiness probe
readiness = health.readiness()  # Runs all checks
```

## Production Best Practices

### 1. Log Configuration

```python
import os

# Different configs for dev/prod
if os.getenv("ENV") == "production":
    configure_logging(
        level="INFO",
        log_file="/var/log/app/app.log",
        json_format=True
    )
else:
    configure_logging(
        level="DEBUG",
        json_format=False  # Human-readable for dev
    )
```

### 2. Metrics Naming

Follow Prometheus naming conventions:

- Use `_total` suffix for counters: `requests_total`
- Use base units: `duration_seconds`, `bytes`, not `duration_ms` or `megabytes`
- Use descriptive names: `http_requests_total{method="GET", status="200"}`

### 3. Health Check Best Practices

- **Liveness**: Should only fail if app needs restart (e.g., deadlock)
- **Readiness**: Should fail if app can't serve requests (e.g., DB down)
- Keep checks fast (< 1 second)
- Don't cascade failures (one failing check shouldn't break others)

### 4. Performance Considerations

```python
# Sample high-frequency metrics in production
import random

if random.random() < 0.1:  # Sample 10%
    metrics.histogram("high_frequency_metric").observe(value)

# Reset metrics periodically to control memory
if should_reset_daily():
    metrics.reset()
```

## Integration with HTTP Servers

### Flask Example

```python
from flask import Flask, jsonify
from observability import get_metrics_collector, get_health_checker

app = Flask(__name__)

@app.route("/metrics")
def metrics():
    return get_metrics_collector().export_prometheus(), 200, {
        "Content-Type": "text/plain; version=0.0.4"
    }

@app.route("/health/live")
def liveness():
    result = get_health_checker().liveness()
    return jsonify({"status": result.status.value}), 200

@app.route("/health/ready")
def readiness():
    result = get_health_checker().readiness()
    status_code = 200 if result.status.value == "healthy" else 503
    return jsonify(result.to_dict()), status_code
```

### FastAPI Example

```python
from fastapi import FastAPI, Response
from observability import get_metrics_collector, get_health_checker

app = FastAPI()

@app.get("/metrics")
def metrics():
    prometheus_text = get_metrics_collector().export_prometheus()
    return Response(
        content=prometheus_text,
        media_type="text/plain; version=0.0.4"
    )

@app.get("/health/live")
def liveness():
    result = get_health_checker().liveness()
    return {"status": result.status.value}

@app.get("/health/ready")
def readiness():
    result = get_health_checker().readiness()
    return result.to_dict()
```

## Thread Safety

All components are thread-safe and can be used in multi-threaded applications:

```python
from concurrent.futures import ThreadPoolExecutor

metrics = get_metrics_collector()

def worker(task_id):
    metrics.counter("tasks_completed").inc()
    # Safe to call from multiple threads

with ThreadPoolExecutor(max_workers=10) as executor:
    executor.map(worker, range(100))
```

## Dependencies

Core module has no external dependencies (uses only Python stdlib).

For full functionality:
- `pytest` - for running tests
- `pytest-cov` - for coverage reports
- `psutil` - for system resource monitoring (optional)

## License

MIT License - see LICENSE file for details.

## Contributing

1. Write tests for new features
2. Ensure all tests pass: `pytest tests/`
3. Follow existing code style
4. Update documentation

## Support

- Documentation: `/docs/OBSERVABILITY.md`
- Examples: `/examples/`
- Tests: `/tests/test_*.py`

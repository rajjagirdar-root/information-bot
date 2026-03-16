# Observability Guide

This guide covers the observability features built into the information-bot system, including structured logging, metrics collection, and health checks.

## Table of Contents

- [Overview](#overview)
- [Structured Logging](#structured-logging)
- [Metrics Collection](#metrics-collection)
- [Health Checks](#health-checks)
- [Deployment Integration](#deployment-integration)
- [Monitoring Best Practices](#monitoring-best-practices)

---

## Overview

The observability module provides three core capabilities:

1. **Structured JSON Logging**: Machine-parsable logs with contextual metadata
2. **Metrics Collection**: Counters, gauges, and histograms for performance tracking
3. **Health Checks**: Liveness and readiness endpoints for orchestration

All components are thread-safe and designed for production use.

---

## Structured Logging

### Quick Start

```python
from observability import configure_logging, get_logger

# Configure logging (do once at application startup)
configure_logging(
    level="INFO",
    log_file="logs/app.log",
    json_format=True
)

# Get a logger with context
logger = get_logger(__name__, collector="RSSCollector", source="hn_feed")

# Log with additional context
logger.info("Starting fetch", extra={"url": feed_url, "timeout": 30})
logger.error("Fetch failed", extra={"error": str(e)}, exc_info=True)
```

### Log Format

All logs are output as JSON with the following structure:

```json
{
  "timestamp": "2024-01-15T10:30:45.123456Z",
  "level": "INFO",
  "logger": "collectors.rss",
  "message": "Starting fetch",
  "collector": "RSSCollector",
  "source": "hn_feed",
  "url": "https://hnrss.org/frontpage",
  "timeout": 30,
  "source": {
    "file": "/app/collectors/rss.py",
    "line": 42,
    "function": "fetch"
  }
}
```

### Configuration Options

```python
configure_logging(
    level="INFO",          # Log level: DEBUG, INFO, WARNING, ERROR, CRITICAL
    log_file="app.log",    # Optional: file path for logs (None = stderr only)
    json_format=True       # True = JSON, False = human-readable
)
```

### Development vs Production

**Development** (human-readable logs to console):
```python
configure_logging(level="DEBUG", json_format=False)
```

**Production** (JSON logs to file and stderr):
```python
configure_logging(level="INFO", log_file="logs/app.log", json_format=True)
```

### Contextual Logging

Add persistent context to all log messages from a logger:

```python
logger = get_logger(
    __name__,
    collector="RSSCollector",
    environment="production",
    region="us-east-1"
)

# All logs from this logger will include collector, environment, region
logger.info("Processing feed")
```

### Exception Logging

```python
try:
    result = fetch_data()
except Exception as e:
    logger.error("Fetch failed", extra={"url": url}, exc_info=True)
```

Exception logs include:
- Exception type
- Exception message
- Full traceback

### Helper Functions

```python
from observability import log_collector_run

log_collector_run(
    logger=logger,
    collector_name="RSSCollector",
    status="success",
    duration_ms=123.45,
    item_count=10
)
```

---

## Metrics Collection

### Quick Start

```python
from observability import get_metrics_collector

metrics = get_metrics_collector()

# Counters (monotonically increasing)
metrics.counter("collector_runs_total", labels={"collector": "rss", "status": "success"}).inc()

# Gauges (values that go up and down)
metrics.gauge("active_collectors").set(3)

# Histograms (track distributions)
metrics.histogram("fetch_duration_seconds", labels={"collector": "rss"}).observe(1.23)
```

### Counter Metrics

Counters track cumulative totals (always increasing):

```python
# Basic counter
counter = metrics.counter("requests_total")
counter.inc()        # Increment by 1
counter.inc(5)       # Increment by 5

# Counter with labels
counter = metrics.counter(
    "collector_runs_total",
    labels={"collector": "rss", "status": "success"}
)
counter.inc()

# Get current value
current = counter.get()
```

**Recommended counters:**
- `collector_runs_total{collector, status}` - Total collector runs
- `items_collected_total{collector}` - Total items collected
- `errors_total{collector, error_type}` - Total errors by type
- `http_requests_total{method, status}` - HTTP requests

### Gauge Metrics

Gauges track current values that can increase or decrease:

```python
gauge = metrics.gauge("active_collectors")
gauge.set(5)        # Set to specific value
gauge.inc(1)        # Increment by 1
gauge.dec(1)        # Decrement by 1

current = gauge.get()
```

**Recommended gauges:**
- `active_collectors` - Current number of running collectors
- `queue_size` - Items in processing queue
- `memory_usage_bytes` - Current memory usage
- `database_connections` - Active DB connections

### Histogram Metrics

Histograms track distributions (e.g., request durations):

```python
hist = metrics.histogram("fetch_duration_seconds")
hist.observe(1.23)
hist.observe(0.56)
hist.observe(2.10)

# Get statistics
summary = hist.get_summary()
# {
#     "count": 3,
#     "sum": 3.89,
#     "min": 0.56,
#     "max": 2.10,
#     "avg": 1.30,
#     "p50": 1.23,
#     "p95": 2.10,
#     "p99": 2.10
# }
```

**Recommended histograms:**
- `fetch_duration_seconds{collector}` - Time to fetch data
- `parse_duration_seconds{collector}` - Time to parse data
- `items_per_run{collector}` - Items collected per run

### Exporting Metrics

**JSON Format** (for custom dashboards):
```python
all_metrics = metrics.get_all_metrics()
# Returns dict with counters, gauges, histograms, metadata
```

**Prometheus Format** (for Prometheus scraping):
```python
prometheus_text = metrics.export_prometheus()
# Returns Prometheus exposition format
```

### Thread Safety

All metrics are thread-safe and can be used concurrently:

```python
from concurrent.futures import ThreadPoolExecutor

def collect_data(collector_name):
    metrics.counter("runs", labels={"collector": collector_name}).inc()
    # ... collect data ...

with ThreadPoolExecutor(max_workers=10) as executor:
    executor.map(collect_data, collector_names)
```

---

## Health Checks

### Quick Start

```python
from observability import get_health_checker, HealthCheckResult, HealthStatus

health = get_health_checker()

# Register custom checks
def check_database():
    try:
        # Test database connection
        db.ping()
        return HealthCheckResult(
            name="database",
            status=HealthStatus.HEALTHY,
            message="Database connection OK"
        )
    except Exception as e:
        return HealthCheckResult(
            name="database",
            status=HealthStatus.UNHEALTHY,
            message=f"Database error: {e}"
        )

health.register_check("database", check_database)

# Check overall health
status = health.check_health()
print(status.to_dict())
```

### Health Status Levels

- **HEALTHY**: All systems operational
- **DEGRADED**: System functional but with issues (e.g., high latency)
- **UNHEALTHY**: Critical failures, system not operational

### Liveness Check

Basic check that the application is running:

```python
liveness = health.liveness()
# Always returns HEALTHY if code is executing
```

**Use for**: Kubernetes liveness probes, process monitoring

### Readiness Check

Comprehensive check that the application is ready to serve requests:

```python
readiness = health.readiness()
# Runs all registered checks, returns aggregated status
```

**Use for**: Kubernetes readiness probes, load balancer health checks

### Registering Custom Checks

```python
def check_external_api():
    try:
        response = requests.get("https://api.example.com/health", timeout=5)
        if response.status_code == 200:
            return HealthCheckResult(
                name="external_api",
                status=HealthStatus.HEALTHY,
                message="API responding",
                details={"latency_ms": response.elapsed.total_seconds() * 1000}
            )
        else:
            return HealthCheckResult(
                name="external_api",
                status=HealthStatus.DEGRADED,
                message=f"API returned {response.status_code}"
            )
    except Exception as e:
        return HealthCheckResult(
            name="external_api",
            status=HealthStatus.UNHEALTHY,
            message=f"API unreachable: {e}"
        )

health.register_check("external_api", check_external_api)
```

### Default Checks

Register default system checks:

```python
from observability.health import register_default_checks

register_default_checks(health)
```

**Includes:**
- System resources (CPU, memory)
- More checks can be added as needed

### Health Check Response Format

```json
{
  "status": "healthy",
  "timestamp": "2024-01-15T10:30:45.123456Z",
  "uptime_seconds": 3600.5,
  "checks": [
    {
      "name": "database",
      "status": "healthy",
      "message": "Database connection OK",
      "duration_ms": 5.2,
      "details": {
        "connections": 5,
        "max_connections": 100
      }
    },
    {
      "name": "external_api",
      "status": "degraded",
      "message": "High latency",
      "duration_ms": 1500.0,
      "details": {
        "latency_ms": 1500
      }
    }
  ]
}
```

---

## Deployment Integration

### Docker Example

```dockerfile
FROM python:3.10-slim

WORKDIR /app
COPY . /app

RUN pip install -r requirements.txt

# Health check endpoint (if using HTTP server)
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD python -c "from observability import get_health_checker; \
                   import sys; \
                   sys.exit(0 if get_health_checker().liveness().status.value == 'healthy' else 1)"

CMD ["python", "main.py"]
```

### Kubernetes Deployment

```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: information-bot
spec:
  replicas: 3
  template:
    spec:
      containers:
      - name: bot
        image: information-bot:latest
        ports:
        - containerPort: 8080
        livenessProbe:
          httpGet:
            path: /health/live
            port: 8080
          initialDelaySeconds: 10
          periodSeconds: 30
        readinessProbe:
          httpGet:
            path: /health/ready
            port: 8080
          initialDelaySeconds: 5
          periodSeconds: 10
```

### Prometheus Integration

**Expose metrics endpoint** (using Flask example):

```python
from flask import Flask, jsonify
from observability import get_metrics_collector, get_health_checker

app = Flask(__name__)

@app.route("/metrics")
def metrics():
    return get_metrics_collector().export_prometheus(), 200, {
        "Content-Type": "text/plain; charset=utf-8"
    }

@app.route("/health/live")
def liveness():
    result = get_health_checker().liveness()
    return jsonify({
        "status": result.status.value,
        "message": result.message
    }), 200

@app.route("/health/ready")
def readiness():
    result = get_health_checker().readiness()
    return jsonify(result.to_dict()), \
        200 if result.status == HealthStatus.HEALTHY else 503
```

**Prometheus scrape config:**

```yaml
scrape_configs:
  - job_name: 'information-bot'
    static_configs:
      - targets: ['information-bot:8080']
    metrics_path: '/metrics'
    scrape_interval: 15s
```

### Log Aggregation (ELK/Splunk)

**Filebeat configuration** for shipping JSON logs:

```yaml
filebeat.inputs:
- type: log
  enabled: true
  paths:
    - /var/log/information-bot/*.log
  json.keys_under_root: true
  json.add_error_key: true

output.elasticsearch:
  hosts: ["elasticsearch:9200"]
  index: "information-bot-%{+yyyy.MM.dd}"
```

**CloudWatch Logs** (AWS):

```python
import watchtower
import logging

# Add CloudWatch handler
logger = logging.getLogger()
logger.addHandler(watchtower.CloudWatchLogHandler(
    log_group="information-bot",
    stream_name="production"
))
```

---

## Monitoring Best Practices

### 1. Set Up Alerts

**Critical alerts:**
- Error rate > 5% for 5 minutes
- Any collector unhealthy for > 2 minutes
- Memory usage > 90%
- Zero successful runs in last hour

**Example Prometheus alert:**
```yaml
groups:
- name: information-bot
  rules:
  - alert: HighErrorRate
    expr: rate(collector_runs_total{status="error"}[5m]) > 0.05
    for: 5m
    annotations:
      summary: "High error rate detected"
      description: "Error rate is {{ $value }} per second"
```

### 2. Dashboard Design

**Key metrics to visualize:**

1. **Overview Dashboard:**
   - Total runs (success/failure)
   - Items collected over time
   - Current active collectors
   - System health status

2. **Performance Dashboard:**
   - Fetch duration (p50, p95, p99)
   - Items per run distribution
   - Error rate by collector
   - Memory/CPU usage

3. **Error Dashboard:**
   - Errors by type
   - Failed collectors
   - Recent error logs
   - Error rate trends

### 3. Log Queries

**Find failed collector runs:**
```
level:ERROR AND collector:* AND status:error
```

**High-latency fetches:**
```
message:"Collector run completed" AND duration_ms:>5000
```

**Exceptions by type:**
```
exception.type:* | stats count by exception.type
```

### 4. Retention Policies

**Metrics:**
- Raw metrics: 30 days
- 5-minute aggregates: 90 days
- 1-hour aggregates: 1 year

**Logs:**
- DEBUG logs: 7 days
- INFO logs: 30 days
- ERROR logs: 90 days

### 5. Performance Optimization

**Reduce log volume:**
```python
# Only log DEBUG in development
if os.getenv("ENV") == "production":
    configure_logging(level="INFO", json_format=True)
else:
    configure_logging(level="DEBUG", json_format=False)
```

**Sampling for high-volume metrics:**
```python
# Sample 10% of requests for histogram
if random.random() < 0.1:
    metrics.histogram("fetch_duration").observe(duration)
```

### 6. Testing Observability

**Test log format:**
```python
def test_log_format():
    configure_logging(json_format=True)
    logger = get_logger(__name__)
    # Capture log output and validate JSON
```

**Test metrics accuracy:**
```python
def test_counter_accuracy():
    metrics = MetricsCollector()
    counter = metrics.counter("test")
    counter.inc(10)
    assert counter.get() == 10
```

**Test health checks:**
```python
def test_health_check():
    health = HealthCheck()
    # Register mock checks
    # Verify status aggregation
```

---

## Troubleshooting

### Issue: Logs not in JSON format

**Solution:** Ensure `json_format=True` in `configure_logging()`:
```python
configure_logging(level="INFO", json_format=True)
```

### Issue: Metrics not showing up

**Solution:** Ensure using the singleton:
```python
# DO THIS:
metrics = get_metrics_collector()

# NOT THIS:
metrics = MetricsCollector()  # Creates new instance
```

### Issue: Health check always fails

**Solution:** Check exception handling in custom checks:
```python
def check_database():
    try:
        # ... check logic ...
        return HealthCheckResult(...)
    except Exception as e:
        # Must return HealthCheckResult, not raise
        return HealthCheckResult(
            name="database",
            status=HealthStatus.UNHEALTHY,
            message=str(e)
        )
```

### Issue: High memory usage from metrics

**Solution:** Reset metrics periodically or use sampling:
```python
# Reset daily
if should_reset():
    metrics.reset()

# Or sample
if random.random() < 0.1:
    metrics.histogram("duration").observe(value)
```

---

## Examples

See the following files for complete examples:
- `examples/logging_example.py` - Logging setup and usage
- `examples/metrics_example.py` - Metrics collection patterns
- `examples/health_example.py` - Health check setup
- `examples/integration_example.py` - Full integration with collectors

---

## API Reference

For detailed API documentation, see:
- `observability/logger.py` - Logging classes and functions
- `observability/metrics.py` - Metrics classes and functions
- `observability/health.py` - Health check classes and functions

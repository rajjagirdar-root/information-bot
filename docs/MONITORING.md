# Monitoring Guide

This guide covers monitoring the information-bot system in production.

## Quick Reference

| Metric | Type | Description | Alert Threshold |
|--------|------|-------------|----------------|
| `collector_runs_total{status="success"}` | Counter | Successful collector runs | - |
| `collector_runs_total{status="error"}` | Counter | Failed collector runs | Error rate > 5% for 5m |
| `items_collected_total` | Counter | Total items collected | - |
| `collector_duration_seconds` | Histogram | Collector execution time | p95 > 60s |
| `active_collectors` | Gauge | Currently running collectors | - |

## Key Metrics

### Success Rate

```promql
# Overall success rate (last 5 minutes)
rate(collector_runs_total{status="success"}[5m]) 
/ 
rate(collector_runs_total[5m])

# Per-collector success rate
rate(collector_runs_total{status="success"}[5m]) 
/ 
rate(collector_runs_total[5m]) 
by (collector)
```

### Error Rate

```promql
# Errors per second
rate(collector_runs_total{status="error"}[5m])

# Error rate percentage
rate(collector_runs_total{status="error"}[5m]) 
/ 
rate(collector_runs_total[5m]) * 100
```

### Performance

```promql
# Average duration
rate(collector_duration_seconds_sum[5m]) 
/ 
rate(collector_duration_seconds_count[5m])

# 95th percentile duration
histogram_quantile(0.95, 
  rate(collector_duration_seconds_bucket[5m])
)

# 99th percentile duration
histogram_quantile(0.99, 
  rate(collector_duration_seconds_bucket[5m])
)
```

### Throughput

```promql
# Items collected per second
rate(items_collected_total[5m])

# Items per run (average)
rate(items_collected_total[5m]) 
/ 
rate(collector_runs_total{status="success"}[5m])
```

## Alerting Rules

### Critical Alerts

```yaml
groups:
- name: information-bot-critical
  rules:
  # Service is down
  - alert: ServiceDown
    expr: up{job="information-bot"} == 0
    for: 2m
    labels:
      severity: critical
    annotations:
      summary: "Information bot is down"
      description: "Service has been down for 2 minutes"
  
  # High error rate
  - alert: HighErrorRate
    expr: |
      rate(collector_runs_total{status="error"}[5m]) 
      / 
      rate(collector_runs_total[5m]) > 0.20
    for: 5m
    labels:
      severity: critical
    annotations:
      summary: "High error rate: {{ $value | humanizePercentage }}"
      description: "Error rate above 20% for 5 minutes"
  
  # No successful runs
  - alert: NoSuccessfulRuns
    expr: |
      rate(collector_runs_total{status="success"}[1h]) == 0
    for: 1h
    labels:
      severity: critical
    annotations:
      summary: "No successful collector runs in the last hour"
```

### Warning Alerts

```yaml
groups:
- name: information-bot-warnings
  rules:
  # Elevated error rate
  - alert: ElevatedErrorRate
    expr: |
      rate(collector_runs_total{status="error"}[5m]) 
      / 
      rate(collector_runs_total[5m]) > 0.05
    for: 10m
    labels:
      severity: warning
    annotations:
      summary: "Elevated error rate: {{ $value | humanizePercentage }}"
      description: "Error rate above 5% for 10 minutes"
  
  # Slow collectors
  - alert: SlowCollectorPerformance
    expr: |
      histogram_quantile(0.95, 
        rate(collector_duration_seconds_bucket[5m])
      ) > 60
    for: 10m
    labels:
      severity: warning
    annotations:
      summary: "Slow collector performance"
      description: "P95 duration above 60s: {{ $value }}s"
  
  # Low throughput
  - alert: LowThroughput
    expr: |
      rate(items_collected_total[5m]) < 1
    for: 30m
    labels:
      severity: warning
    annotations:
      summary: "Low collection throughput"
      description: "Collecting fewer than 1 item/sec: {{ $value }}"
```

## Grafana Dashboards

### Overview Dashboard

Panels to include:

1. **Status Panel**
   - Current health status (healthy/degraded/unhealthy)
   - Uptime
   - Active collectors

2. **Run Statistics**
   - Total runs (counter)
   - Success rate (gauge)
   - Error rate (gauge)
   - Items collected (counter)

3. **Performance Graphs**
   - Run duration over time (p50, p95, p99)
   - Throughput (items/sec)
   - Error rate over time

4. **Recent Errors**
   - Table of recent errors from logs
   - Error breakdown by type

### Sample Grafana JSON

```json
{
  "dashboard": {
    "title": "Information Bot - Overview",
    "panels": [
      {
        "title": "Success Rate (5m)",
        "type": "gauge",
        "targets": [{
          "expr": "rate(collector_runs_total{status=\"success\"}[5m]) / rate(collector_runs_total[5m])"
        }],
        "thresholds": [
          { "value": 0.95, "color": "green" },
          { "value": 0.90, "color": "yellow" },
          { "value": 0, "color": "red" }
        ]
      },
      {
        "title": "Collector Duration (p95)",
        "type": "graph",
        "targets": [{
          "expr": "histogram_quantile(0.95, rate(collector_duration_seconds_bucket[5m]))",
          "legendFormat": "{{ collector }}"
        }]
      },
      {
        "title": "Items Collected per Second",
        "type": "graph",
        "targets": [{
          "expr": "rate(items_collected_total[5m])",
          "legendFormat": "{{ collector }}"
        }]
      }
    ]
  }
}
```

## Log Analysis

### Useful Log Queries

**Find all errors:**
```
level:ERROR
```

**Errors by collector:**
```
level:ERROR | stats count by collector
```

**Slow operations (> 5 seconds):**
```
duration_ms:>5000 | sort -duration_ms
```

**Failed collector runs:**
```
message:"Collector run failed" | stats count by collector, error_type
```

**Recent exceptions:**
```
exception.type:* | head 20
```

### Log Aggregation Setup

**ELK Stack:**
1. Filebeat ships JSON logs to Elasticsearch
2. Logstash parses and enriches if needed
3. Kibana provides UI and dashboards

**Splunk:**
1. Configure universal forwarder to monitor log files
2. Logs auto-parsed as JSON
3. Create dashboards and alerts

**CloudWatch Logs (AWS):**
1. Use watchtower Python library or CloudWatch agent
2. Set up log groups and streams
3. Use CloudWatch Insights for queries

## Health Check Monitoring

### Kubernetes Probes

```yaml
livenessProbe:
  httpGet:
    path: /health/live
    port: 8080
  initialDelaySeconds: 30
  periodSeconds: 30
  timeoutSeconds: 5
  failureThreshold: 3

readinessProbe:
  httpGet:
    path: /health/ready
    port: 8080
  initialDelaySeconds: 10
  periodSeconds: 10
  timeoutSeconds: 3
  failureThreshold: 3
```

### External Monitoring

Use tools like:
- **Pingdom**: HTTP monitoring of /health/ready endpoint
- **UptimeRobot**: Free uptime monitoring
- **Datadog**: Synthetic monitoring with health checks
- **New Relic**: Application performance monitoring

## Performance Tuning

### Identifying Bottlenecks

1. **Check collector duration metrics:**
   ```promql
   topk(5, 
     avg(rate(collector_duration_seconds_sum[5m])) 
     by (collector)
   )
   ```

2. **Look for slow operations in logs:**
   ```
   duration_ms:>10000 | stats avg(duration_ms) by collector
   ```

3. **Check for database contention:**
   ```
   message:"database" AND level:WARNING
   ```

### Optimization Strategies

1. **Increase concurrency** for I/O-bound collectors
2. **Implement caching** for frequently fetched data
3. **Batch database writes** to reduce overhead
4. **Sample metrics** for high-frequency operations
5. **Adjust collector schedules** to spread load

## Troubleshooting Playbook

### High Error Rate

1. Check recent error logs:
   ```
   level:ERROR | head 20
   ```

2. Identify failing collector:
   ```promql
   rate(collector_runs_total{status="error"}[5m]) by (collector)
   ```

3. Check external dependencies (API status, network)

4. Review recent deployments or config changes

### Slow Performance

1. Check duration percentiles:
   ```promql
   histogram_quantile(0.95, 
     rate(collector_duration_seconds_bucket[5m])
   ) by (collector)
   ```

2. Identify slow collectors in logs:
   ```
   message:"Collector run completed" duration_ms:>30000
   ```

3. Check system resources (CPU, memory)

4. Look for external API latency

### No Data Collection

1. Check if service is running:
   ```promql
   up{job="information-bot"}
   ```

2. Check active collectors:
   ```promql
   active_collectors
   ```

3. Review recent logs for errors

4. Verify schedules and configuration

## Capacity Planning

### Metrics to Track

1. **Memory usage trend:** `memory_usage_bytes`
2. **CPU usage trend:** `cpu_percent`
3. **Database size growth:** `database_size_bytes`
4. **Request rate growth:** `rate(collector_runs_total[1h])`

### Scaling Indicators

Scale up when:
- CPU > 70% for extended periods
- Memory > 80% for extended periods
- P95 latency increasing over time
- Error rate increasing under normal load

## Integration with PagerDuty

```yaml
receivers:
- name: 'pagerduty'
  pagerduty_configs:
  - service_key: '<your-service-key>'
    description: '{{ .GroupLabels.alertname }} - {{ .CommonAnnotations.summary }}'

route:
  group_by: ['alertname']
  group_wait: 10s
  group_interval: 10s
  repeat_interval: 1h
  receiver: 'pagerduty'
  routes:
  - match:
      severity: critical
    receiver: pagerduty
```

## Maintenance Windows

Schedule maintenance during low-traffic periods:

```yaml
# Silence alerts during maintenance
amtool silence add \
  --start="2024-01-15T02:00:00Z" \
  --end="2024-01-15T04:00:00Z" \
  --comment="Scheduled maintenance" \
  job="information-bot"
```

## Resources

- [Prometheus Query Examples](https://prometheus.io/docs/prometheus/latest/querying/examples/)
- [Grafana Dashboard Best Practices](https://grafana.com/docs/grafana/latest/best-practices/)
- [Alert Runbooks Template](https://github.com/kubernetes-monitoring/kubernetes-mixin/tree/master/runbook)

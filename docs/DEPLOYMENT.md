# Deployment Guide

This guide covers deploying the information-bot data collection system in production environments.

## Table of Contents

- [Prerequisites](#prerequisites)
- [Installation](#installation)
- [Configuration](#configuration)
- [Docker Deployment](#docker-deployment)
- [Kubernetes Deployment](#kubernetes-deployment)
- [Monitoring Setup](#monitoring-setup)
- [Backup and Recovery](#backup-and-recovery)
- [Security Best Practices](#security-best-practices)
- [Troubleshooting](#troubleshooting)

---

## Prerequisites

### System Requirements

- **Python**: 3.10 or higher
- **Memory**: Minimum 512MB RAM (1GB recommended)
- **Storage**: 1GB for application + storage for database
- **CPU**: 1 core minimum (2 cores recommended)

### Dependencies

```bash
# Python packages
beautifulsoup4>=4.12.0
requests>=2.31.0
feedparser>=6.0.0
pytest>=7.4.0
pytest-cov>=4.1.0
psutil>=5.9.0
```

### Optional Dependencies

- **Docker**: For containerized deployment
- **Kubernetes**: For orchestrated deployment
- **Prometheus**: For metrics collection
- **ELK/Splunk**: For log aggregation

---

## Installation

### Local Installation

```bash
# Clone repository
git clone https://github.com/your-org/information-bot.git
cd information-bot

# Create virtual environment
python3 -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# Verify installation
python -c "from observability import get_logger; print('✓ Installation successful')"
```

### System-Wide Installation

```bash
# Install as system package
sudo pip install -r requirements.txt

# Create system user
sudo useradd -r -s /bin/false infobot

# Set up directories
sudo mkdir -p /var/lib/infobot /var/log/infobot
sudo chown -R infobot:infobot /var/lib/infobot /var/log/infobot
```

---

## Configuration

### Environment Variables

Create a `.env` file:

```bash
# Application settings
ENV=production                    # production, staging, development
LOG_LEVEL=INFO                   # DEBUG, INFO, WARNING, ERROR
LOG_FILE=/var/log/infobot/app.log
LOG_FORMAT=json                  # json, text

# Database settings
DATABASE_PATH=/var/lib/infobot/data.db

# Collector settings
COLLECTOR_TIMEOUT=60             # Seconds
COLLECTOR_RETRIES=3
COLLECTOR_CONCURRENCY=5

# Monitoring
METRICS_ENABLED=true
HEALTH_CHECK_PORT=8080
```

### Configuration File

Create `config.yaml`:

```yaml
# Collector configuration
collectors:
  rss:
    enabled: true
    schedule: "*/30 * * * *"  # Every 30 minutes
    timeout: 60
    feeds:
      - url: https://hnrss.org/frontpage
        limit: 50
      - url: https://example.com/feed.xml
        limit: 100
  
  github:
    enabled: true
    schedule: "0 */6 * * *"   # Every 6 hours
    timeout: 120
    languages:
      - python
      - javascript

# Logging configuration
logging:
  level: INFO
  format: json
  file: /var/log/infobot/app.log
  rotation:
    max_bytes: 104857600  # 100MB
    backup_count: 10

# Metrics configuration
metrics:
  enabled: true
  port: 8080
  path: /metrics

# Health checks
health:
  enabled: true
  port: 8080
  liveness_path: /health/live
  readiness_path: /health/ready
```

### Loading Configuration

```python
import os
import yaml
from pathlib import Path

def load_config():
    config_path = os.getenv("CONFIG_PATH", "config.yaml")
    with open(config_path) as f:
        return yaml.safe_load(f)

config = load_config()
```

---

## Docker Deployment

### Dockerfile

Create `Dockerfile`:

```dockerfile
FROM python:3.10-slim

# Install system dependencies
RUN apt-get update && apt-get install -y \
    gcc \
    && rm -rf /var/lib/apt/lists/*

# Create app user
RUN useradd -m -u 1000 infobot

# Set working directory
WORKDIR /app

# Copy requirements and install
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY --chown=infobot:infobot . .

# Create data and log directories
RUN mkdir -p /data /logs && chown -R infobot:infobot /data /logs

# Switch to non-root user
USER infobot

# Expose ports
EXPOSE 8080

# Health check
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD python -c "from observability import get_health_checker; \
                   import sys; \
                   h = get_health_checker().liveness(); \
                   sys.exit(0 if h.status.value == 'healthy' else 1)" || exit 1

# Run application
CMD ["python", "main.py"]
```

### Docker Compose

Create `docker-compose.yml`:

```yaml
version: '3.8'

services:
  infobot:
    build: .
    container_name: information-bot
    restart: unless-stopped
    environment:
      - ENV=production
      - LOG_LEVEL=INFO
      - LOG_FILE=/logs/app.log
      - DATABASE_PATH=/data/infobot.db
    volumes:
      - ./data:/data
      - ./logs:/logs
      - ./config.yaml:/app/config.yaml:ro
    ports:
      - "8080:8080"
    healthcheck:
      test: ["CMD", "curl", "-f", "http://localhost:8080/health/live"]
      interval: 30s
      timeout: 3s
      retries: 3
    logging:
      driver: "json-file"
      options:
        max-size: "10m"
        max-file: "3"
  
  prometheus:
    image: prom/prometheus:latest
    container_name: prometheus
    volumes:
      - ./prometheus.yml:/etc/prometheus/prometheus.yml:ro
      - prometheus-data:/prometheus
    ports:
      - "9090:9090"
    command:
      - '--config.file=/etc/prometheus/prometheus.yml'
      - '--storage.tsdb.path=/prometheus'
    depends_on:
      - infobot

volumes:
  prometheus-data:
```

### Build and Run

```bash
# Build image
docker build -t information-bot:latest .

# Run with docker-compose
docker-compose up -d

# View logs
docker-compose logs -f infobot

# Check health
curl http://localhost:8080/health/ready

# Stop
docker-compose down
```

---

## Kubernetes Deployment

### Deployment Manifest

Create `k8s/deployment.yaml`:

```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: information-bot
  namespace: data-collection
  labels:
    app: information-bot
    version: v1
spec:
  replicas: 3
  strategy:
    type: RollingUpdate
    rollingUpdate:
      maxSurge: 1
      maxUnavailable: 0
  selector:
    matchLabels:
      app: information-bot
  template:
    metadata:
      labels:
        app: information-bot
        version: v1
      annotations:
        prometheus.io/scrape: "true"
        prometheus.io/port: "8080"
        prometheus.io/path: "/metrics"
    spec:
      serviceAccountName: information-bot
      securityContext:
        runAsNonRoot: true
        runAsUser: 1000
        fsGroup: 1000
      containers:
      - name: infobot
        image: information-bot:v1.0.0
        imagePullPolicy: IfNotPresent
        ports:
        - name: http
          containerPort: 8080
          protocol: TCP
        env:
        - name: ENV
          value: "production"
        - name: LOG_LEVEL
          value: "INFO"
        - name: LOG_FORMAT
          value: "json"
        - name: DATABASE_PATH
          value: "/data/infobot.db"
        resources:
          requests:
            memory: "256Mi"
            cpu: "200m"
          limits:
            memory: "512Mi"
            cpu: "500m"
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
        volumeMounts:
        - name: data
          mountPath: /data
        - name: config
          mountPath: /app/config.yaml
          subPath: config.yaml
          readOnly: true
      volumes:
      - name: data
        persistentVolumeClaim:
          claimName: infobot-data
      - name: config
        configMap:
          name: infobot-config
```

### Service

Create `k8s/service.yaml`:

```yaml
apiVersion: v1
kind: Service
metadata:
  name: information-bot
  namespace: data-collection
  labels:
    app: information-bot
spec:
  type: ClusterIP
  ports:
  - port: 8080
    targetPort: 8080
    protocol: TCP
    name: http
  selector:
    app: information-bot
```

### ConfigMap

Create `k8s/configmap.yaml`:

```yaml
apiVersion: v1
kind: ConfigMap
metadata:
  name: infobot-config
  namespace: data-collection
data:
  config.yaml: |
    collectors:
      rss:
        enabled: true
        schedule: "*/30 * * * *"
        timeout: 60
    logging:
      level: INFO
      format: json
    metrics:
      enabled: true
      port: 8080
```

### PersistentVolumeClaim

Create `k8s/pvc.yaml`:

```yaml
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: infobot-data
  namespace: data-collection
spec:
  accessModes:
    - ReadWriteOnce
  resources:
    requests:
      storage: 10Gi
  storageClassName: standard
```

### Deploy to Kubernetes

```bash
# Create namespace
kubectl create namespace data-collection

# Apply manifests
kubectl apply -f k8s/configmap.yaml
kubectl apply -f k8s/pvc.yaml
kubectl apply -f k8s/deployment.yaml
kubectl apply -f k8s/service.yaml

# Check deployment
kubectl -n data-collection get pods
kubectl -n data-collection get svc

# View logs
kubectl -n data-collection logs -f deployment/information-bot

# Check health
kubectl -n data-collection port-forward svc/information-bot 8080:8080
curl http://localhost:8080/health/ready
```

---

## Monitoring Setup

### Prometheus Configuration

Create `prometheus.yml`:

```yaml
global:
  scrape_interval: 15s
  evaluation_interval: 15s

scrape_configs:
  - job_name: 'information-bot'
    static_configs:
      - targets: ['information-bot:8080']
    metrics_path: '/metrics'
    scrape_interval: 30s
```

### Grafana Dashboard

Import the dashboard JSON (create `grafana/dashboard.json`):

```json
{
  "dashboard": {
    "title": "Information Bot Monitoring",
    "panels": [
      {
        "title": "Collector Runs",
        "targets": [
          {
            "expr": "rate(collector_runs_total[5m])"
          }
        ]
      },
      {
        "title": "Error Rate",
        "targets": [
          {
            "expr": "rate(collector_runs_total{status=\"error\"}[5m])"
          }
        ]
      },
      {
        "title": "Fetch Duration (p95)",
        "targets": [
          {
            "expr": "histogram_quantile(0.95, fetch_duration_seconds)"
          }
        ]
      }
    ]
  }
}
```

### Alert Rules

Create `alerts.yml`:

```yaml
groups:
- name: information-bot
  interval: 30s
  rules:
  - alert: HighErrorRate
    expr: rate(collector_runs_total{status="error"}[5m]) > 0.05
    for: 5m
    labels:
      severity: warning
    annotations:
      summary: "High error rate detected"
      description: "Error rate is {{ $value }} per second"
  
  - alert: CollectorDown
    expr: up{job="information-bot"} == 0
    for: 2m
    labels:
      severity: critical
    annotations:
      summary: "Information bot is down"
      description: "The information bot has been down for 2 minutes"
  
  - alert: HighMemoryUsage
    expr: memory_usage_bytes > 450000000  # 450MB
    for: 5m
    labels:
      severity: warning
    annotations:
      summary: "High memory usage"
      description: "Memory usage is {{ $value }} bytes"
```

---

## Backup and Recovery

### Database Backup

```bash
#!/bin/bash
# backup.sh

BACKUP_DIR="/backups"
DB_PATH="/data/infobot.db"
TIMESTAMP=$(date +%Y%m%d_%H%M%S)
BACKUP_FILE="$BACKUP_DIR/infobot_$TIMESTAMP.db"

# Create backup
sqlite3 "$DB_PATH" ".backup '$BACKUP_FILE'"

# Compress
gzip "$BACKUP_FILE"

# Keep only last 7 days
find "$BACKUP_DIR" -name "infobot_*.db.gz" -mtime +7 -delete

echo "Backup completed: $BACKUP_FILE.gz"
```

### Automated Backups (Kubernetes CronJob)

```yaml
apiVersion: batch/v1
kind: CronJob
metadata:
  name: infobot-backup
  namespace: data-collection
spec:
  schedule: "0 2 * * *"  # Daily at 2 AM
  jobTemplate:
    spec:
      template:
        spec:
          containers:
          - name: backup
            image: information-bot:latest
            command: ["/app/scripts/backup.sh"]
            volumeMounts:
            - name: data
              mountPath: /data
            - name: backups
              mountPath: /backups
          restartPolicy: OnFailure
          volumes:
          - name: data
            persistentVolumeClaim:
              claimName: infobot-data
          - name: backups
            persistentVolumeClaim:
              claimName: infobot-backups
```

### Recovery

```bash
# Restore from backup
gunzip infobot_20240115_020000.db.gz
cp infobot_20240115_020000.db /data/infobot.db

# Restart application
kubectl -n data-collection rollout restart deployment/information-bot
```

---

## Security Best Practices

### 1. Run as Non-Root User

```dockerfile
# In Dockerfile
RUN useradd -m -u 1000 infobot
USER infobot
```

### 2. Secret Management

**Kubernetes Secrets:**

```yaml
apiVersion: v1
kind: Secret
metadata:
  name: infobot-secrets
  namespace: data-collection
type: Opaque
data:
  api-key: <base64-encoded-key>
```

**Usage in deployment:**

```yaml
env:
- name: API_KEY
  valueFrom:
    secretKeyRef:
      name: infobot-secrets
      key: api-key
```

### 3. Network Policies

```yaml
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: infobot-netpol
  namespace: data-collection
spec:
  podSelector:
    matchLabels:
      app: information-bot
  policyTypes:
  - Ingress
  - Egress
  ingress:
  - from:
    - podSelector:
        matchLabels:
          app: prometheus
    ports:
    - protocol: TCP
      port: 8080
  egress:
  - to:
    - namespaceSelector: {}
    ports:
    - protocol: TCP
      port: 443  # HTTPS for external APIs
```

### 4. Resource Limits

Always set resource limits to prevent resource exhaustion:

```yaml
resources:
  requests:
    memory: "256Mi"
    cpu: "200m"
  limits:
    memory: "512Mi"
    cpu: "500m"
```

### 5. Security Scanning

```bash
# Scan Docker image for vulnerabilities
docker scan information-bot:latest

# Or use Trivy
trivy image information-bot:latest
```

---

## Troubleshooting

### Application Won't Start

**Check logs:**
```bash
# Docker
docker logs information-bot

# Kubernetes
kubectl -n data-collection logs -f deployment/information-bot
```

**Common issues:**
- Missing configuration file
- Database permissions
- Port already in use

### High Memory Usage

**Check metrics:**
```bash
curl http://localhost:8080/metrics | grep memory
```

**Solutions:**
- Reduce collector concurrency
- Implement metric sampling
- Reset metrics periodically

### Collectors Failing

**Check health status:**
```bash
curl http://localhost:8080/health/ready | jq .
```

**Debug specific collector:**
```python
# Enable DEBUG logging
configure_logging(level="DEBUG")
```

### Database Locked

**Symptoms:** `database is locked` errors

**Solutions:**
- Ensure only one writer at a time
- Increase timeout: `PRAGMA busy_timeout = 5000`
- Check for zombie processes

### Metrics Not Showing in Prometheus

**Verify endpoint:**
```bash
curl http://localhost:8080/metrics
```

**Check Prometheus targets:**
```
http://prometheus:9090/targets
```

**Common issues:**
- Incorrect scrape configuration
- Network policy blocking access
- Service selector mismatch

---

## Performance Tuning

### 1. Collector Optimization

```python
# Adjust concurrency
COLLECTOR_CONCURRENCY = 10  # Run 10 collectors in parallel

# Implement caching
from functools import lru_cache

@lru_cache(maxsize=100)
def fetch_feed(url):
    # Cached for repeated fetches
    pass
```

### 2. Database Optimization

```sql
-- Add indexes
CREATE INDEX idx_runs_collector ON runs(script_name, started_at);
CREATE INDEX idx_results_run ON results(run_id);

-- Enable WAL mode
PRAGMA journal_mode=WAL;

-- Increase cache size
PRAGMA cache_size = -64000;  -- 64MB
```

### 3. Logging Optimization

```python
# Sample verbose logs in production
import random

if ENV == "production" and random.random() < 0.1:
    logger.debug("Detailed debug info")  # Only 10% logged
else:
    logger.debug("Detailed debug info")  # All logged in dev
```

---

## Maintenance

### Regular Tasks

**Daily:**
- Check error logs
- Verify backup completion
- Monitor resource usage

**Weekly:**
- Review metrics trends
- Update dependencies (security patches)
- Clean up old data

**Monthly:**
- Review and update alert thresholds
- Capacity planning
- Security audit

### Upgrade Procedure

```bash
# 1. Backup database
./scripts/backup.sh

# 2. Pull new image
docker pull information-bot:v1.1.0

# 3. Update docker-compose.yml or k8s manifests

# 4. Rolling update (Kubernetes)
kubectl -n data-collection set image deployment/information-bot \
    infobot=information-bot:v1.1.0

# 5. Monitor rollout
kubectl -n data-collection rollout status deployment/information-bot

# 6. Verify health
curl http://localhost:8080/health/ready
```

---

## Support

For issues and questions:
- **Issues**: https://github.com/your-org/information-bot/issues
- **Documentation**: https://github.com/your-org/information-bot/docs
- **Community**: https://discord.gg/your-server

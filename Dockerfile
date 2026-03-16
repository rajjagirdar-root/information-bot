# syntax=docker/dockerfile:1

# ── Builder stage ──────────────────────────────────────────────────────────────
FROM python:3.11-slim AS builder

WORKDIR /build

# Install build dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt

# ── Runtime stage ──────────────────────────────────────────────────────────────
FROM python:3.11-slim AS runtime

# Create non-root user
RUN useradd -r -u 1000 -s /sbin/nologin -d /app infobot

# Copy installed packages from builder
COPY --from=builder /install /usr/local

WORKDIR /app

# Copy only necessary application files
COPY --chown=infobot:infobot collectors/ ./collectors/
COPY --chown=infobot:infobot storage/ ./storage/
COPY --chown=infobot:infobot observability/ ./observability/
COPY --chown=infobot:infobot cli.py ./

# Create data and log directories
RUN mkdir -p /data /logs && chown -R infobot:infobot /data /logs

USER infobot

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "\
import urllib.request, sys; \
try: \
    urllib.request.urlopen('http://localhost:8080/health', timeout=4); sys.exit(0) \
except: sys.exit(1)"

CMD ["python", "cli.py"]

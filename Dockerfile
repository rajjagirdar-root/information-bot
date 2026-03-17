# syntax=docker/dockerfile:1

# ── Builder stage ──────────────────────────────────────────────────────────────
FROM python:3.11-slim AS builder

WORKDIR /build

# Install build dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip "setuptools>=78.1.1" && \
    pip install --no-cache-dir --prefix=/install -r requirements.txt

# ── Runtime stage ──────────────────────────────────────────────────────────────
FROM python:3.11-slim AS runtime

# Upgrade pip and setuptools to versions without known CRITICAL/HIGH CVEs
RUN pip install --no-cache-dir --upgrade pip "setuptools>=78.1.1"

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
COPY --chown=infobot:infobot main.py ./
COPY --chown=infobot:infobot scripts/healthcheck.sh ./scripts/healthcheck.sh

# Create data and log directories
RUN mkdir -p /data /logs && chown -R infobot:infobot /data /logs

USER infobot

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD ["sh", "/app/scripts/healthcheck.sh"]

CMD ["python", "main.py"]

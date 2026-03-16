#!/bin/sh
# Health check script used by Dockerfile HEALTHCHECK instruction.
# Exits 0 when the /health endpoint returns HTTP 2xx, 1 otherwise.

set -e

HOST="${HEALTHCHECK_HOST:-localhost}"
PORT="${API_PORT:-8080}"
TIMEOUT="${HEALTHCHECK_TIMEOUT:-4}"

# Use wget (available in slim images) with fallback to python
if command -v wget > /dev/null 2>&1; then
    wget -q --spider --timeout="${TIMEOUT}" "http://${HOST}:${PORT}/health" \
        && exit 0 || exit 1
elif command -v python3 > /dev/null 2>&1; then
    python3 -c "
import urllib.request, sys
try:
    resp = urllib.request.urlopen('http://${HOST}:${PORT}/health', timeout=${TIMEOUT})
    sys.exit(0 if resp.status < 400 else 1)
except Exception as e:
    print('healthcheck failed:', e, file=sys.stderr)
    sys.exit(1)
"
else
    echo "healthcheck: no suitable HTTP client found" >&2
    exit 1
fi

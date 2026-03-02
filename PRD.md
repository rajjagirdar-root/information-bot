# Product Requirements Document: Data Collection Bot

## Overview

A lightweight, extensible data collection bot that runs periodic Python scripts and stores results in a local SQLite database. Designed for automated, scheduled data gathering tasks such as web scraping, API polling, system monitoring, or any custom data pipeline.

---

## Goals

- Execute user-defined Python scripts on a configurable schedule
- Persist collected data reliably in SQLite
- Provide visibility into collection runs (success, failure, output)
- Be easy to extend with new data sources (scripts)
- Run with minimal infrastructure (no external services required)

## Non-Goals

- Real-time streaming data ingestion
- Distributed/multi-node execution
- GUI or web dashboard (CLI only for v1)
- Support for databases other than SQLite (v1)

---

## User Stories

1. **As a developer**, I want to add a new data collection script and have it run automatically on a schedule, so I can gather new data sources without modifying core logic.
2. **As a developer**, I want to view the history of script runs and their results, so I can debug failures and verify data collection is working.
3. **As a developer**, I want collection failures to be logged and retried, so data gaps are minimized.
4. **As a developer**, I want to query collected data via standard SQL, so I can analyze results with any SQLite-compatible tool.

---

## System Architecture

```
┌─────────────────────────────────────────┐
│               Scheduler                 │
│  (cron-style, configurable per script)  │
└────────────────┬────────────────────────┘
                 │ triggers
                 ▼
┌─────────────────────────────────────────┐
│            Script Runner                │
│  - Discovers scripts from /scripts dir  │
│  - Executes each in isolated subprocess │
│  - Captures stdout/stderr + exit code   │
└────────────────┬────────────────────────┘
                 │ writes
                 ▼
┌─────────────────────────────────────────┐
│           SQLite Storage Layer          │
│  - runs table (metadata per execution)  │
│  - results table (script output/data)   │
│  - errors table (failures + tracebacks) │
└─────────────────────────────────────────┘
```

---

## Core Components

### 1. Scheduler

- Reads schedule config from `config.yaml` (cron expression or interval per script)
- Uses `APScheduler` or Python's `schedule` library
- Triggers Script Runner for each due script
- Supports one-off manual triggers via CLI (`bot run <script-name>`)

### 2. Script Runner

- Scripts live in `/scripts/` directory
- Each script is a standalone Python file
- Scripts output data as JSON to stdout (contract enforced)
- Runner captures stdout, stderr, and exit code
- Timeout enforced per script (default: 60s, configurable)
- Scripts run in isolated subprocess (no shared state)

### 3. Storage Layer (SQLite)

**Schema:**

```sql
CREATE TABLE runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    script_name TEXT NOT NULL,
    started_at  DATETIME NOT NULL,
    finished_at DATETIME,
    status      TEXT CHECK(status IN ('running', 'success', 'failure', 'timeout')),
    duration_ms INTEGER
);

CREATE TABLE results (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id      INTEGER REFERENCES runs(id),
    collected_at DATETIME NOT NULL,
    data        TEXT NOT NULL  -- JSON blob from script stdout
);

CREATE TABLE errors (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id      INTEGER REFERENCES runs(id),
    occurred_at DATETIME NOT NULL,
    message     TEXT,
    traceback   TEXT
);
```

### 4. Script Contract

Each script in `/scripts/` must:
- Accept no required arguments (optional: `--dry-run` flag)
- Print a single JSON object or array to stdout on success
- Exit with code `0` on success, non-zero on failure
- Print error details to stderr on failure

Example script output:
```json
{"source": "openweather", "temp_c": 22.4, "humidity": 61, "timestamp": "2025-01-01T12:00:00Z"}
```

### 5. Configuration (`config.yaml`)

```yaml
database:
  path: ./data/bot.db

scripts:
  - name: weather_collector
    path: scripts/weather_collector.py
    schedule: "*/15 * * * *"   # every 15 minutes
    timeout_seconds: 30
    enabled: true

  - name: hacker_news_top
    path: scripts/hn_top.py
    schedule: "0 * * * *"      # every hour
    timeout_seconds: 60
    enabled: true

logging:
  level: INFO
  file: ./logs/bot.log
```

---

## CLI Interface

```
bot run <script-name>       # run a script immediately
bot list                    # list all configured scripts + last run status
bot history <script-name>   # show run history for a script
bot logs <run-id>           # show stdout/stderr for a specific run
bot status                  # show scheduler status and next run times
bot init                    # initialize DB schema
```

---

## Error Handling & Reliability

| Scenario | Behavior |
|---|---|
| Script exits non-zero | Logged as `failure`; error stored in `errors` table |
| Script exceeds timeout | Killed; logged as `timeout` |
| Script outputs invalid JSON | Logged as `failure` with parse error |
| DB write fails | Retry up to 3 times with exponential backoff; log critical error |
| Scheduler misfire (bot was down) | Skip missed runs; log warning |

---

## Directory Structure

```
information-bot/
├── bot/
│   ├── __init__.py
│   ├── scheduler.py       # APScheduler setup
│   ├── runner.py          # subprocess execution
│   ├── storage.py         # SQLite read/write
│   ├── config.py          # config.yaml parsing
│   └── cli.py             # CLI entrypoint
├── scripts/
│   ├── weather_collector.py
│   └── hn_top.py
├── data/
│   └── bot.db             # SQLite database (gitignored)
├── logs/
│   └── bot.log
├── config.yaml
├── requirements.txt
└── README.md
```

---

## Dependencies

| Package | Purpose |
|---|---|
| `apscheduler` | Cron-style scheduling |
| `pyyaml` | Config file parsing |
| `click` | CLI framework |
| `sqlite3` | Built-in; no install needed |

Python 3.10+ required.

---

## Milestones

| Phase | Deliverable |
|---|---|
| v0.1 | DB schema + `bot init`; manual `bot run <script>` working |
| v0.2 | Scheduler running; scripts execute on schedule |
| v0.3 | `bot list`, `bot history`, `bot logs` CLI commands |
| v0.4 | Error handling, retries, timeout enforcement |
| v1.0 | Documentation, example scripts, tested end-to-end |

---

## Open Questions

1. Should scripts be able to write directly to named tables (beyond the generic `results.data` JSON blob)?
2. Do we need authentication/secrets management for scripts that call external APIs?
3. Should the bot support running as a system service (systemd/launchd)?
4. Is there a need for alerting (e.g. email/Slack on repeated failures)?

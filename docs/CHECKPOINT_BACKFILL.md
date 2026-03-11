# Checkpoint & Backfill System

This document describes the checkpoint and backfill system for the information-bot, which provides state persistence for resumable data collection jobs and historical data backfilling.

## Overview

The checkpoint and backfill system consists of three main components:

1. **Database Layer** - SQLite storage with thread-safe operations
2. **Checkpoint Manager** - State persistence for resumable jobs
3. **Backfill Manager** - Date range-based historical data collection

## Architecture

```
┌─────────────────────────────────────────┐
│           CLI Commands                  │
│  (backfill create/run/list/status)     │
└────────────────┬────────────────────────┘
                 │
                 ▼
┌─────────────────────────────────────────┐
│        Backfill Manager                 │
│  - Date range validation                │
│  - Job lifecycle management             │
│  - Progress tracking                    │
└────────────────┬────────────────────────┘
                 │
                 ▼
┌─────────────────────────────────────────┐
│       Checkpoint Manager                │
│  - Create/update checkpoints            │
│  - Resume from last state               │
│  - Error tracking                       │
└────────────────┬────────────────────────┘
                 │
                 ▼
┌─────────────────────────────────────────┐
│         SQLite Database                 │
│  - runs, results, errors                │
│  - checkpoints, backfill_jobs           │
└─────────────────────────────────────────┘
```

## Features

### Checkpoint System

- **Automatic State Persistence**: Save progress at any point during data collection
- **Resume Capability**: Recover from interruptions (crashes, Ctrl-C, errors)
- **Error Tracking**: Track error counts and last error messages
- **Concurrent Jobs**: Support multiple concurrent checkpointed jobs
- **Automatic Cleanup**: Remove old completed/failed checkpoints

### Backfill System

- **Date Range Validation**: Prevent invalid date ranges and future dates
- **Pagination Support**: Split date ranges into manageable chunks
- **Progress Tracking**: Track processed dates and item counts
- **Pause/Resume**: Pause long-running jobs and resume later
- **Job Management**: List, filter, and monitor backfill jobs

## Usage

### Basic Checkpoint Usage

```python
from storage import Database, CheckpointManager

# Initialize
db = Database("data/information_bot.db")
checkpoint_manager = CheckpointManager(db)

# Create checkpoint
job_id = checkpoint_manager.create_checkpoint(
    "MyCollector",
    progress_data={
        "processed_items": 100,
        "cursor": "page_5",
        "last_id": "abc123"
    }
)

# Update progress
checkpoint_manager.update_checkpoint(
    job_id,
    progress_data={
        "processed_items": 200,
        "cursor": "page_10",
        "last_id": "xyz789"
    }
)

# Mark completed
checkpoint_manager.mark_completed(job_id)

# Or mark failed
checkpoint_manager.mark_failed(job_id, "Connection timeout")
```

### Using CheckpointableCollector Mixin

```python
from collectors.base import BaseCollector
from storage.checkpoint import CheckpointableCollector

class MyCollector(BaseCollector, CheckpointableCollector):
    def __init__(self, checkpoint_manager, job_id=None, **kwargs):
        BaseCollector.__init__(self, **kwargs)
        CheckpointableCollector.__init__(self, checkpoint_manager, job_id)
    
    def fetch(self):
        # Check if resuming
        if self.checkpoint_data:
            cursor = self.checkpoint_data.get("cursor")
            # Resume from cursor
        else:
            cursor = None
            # Start from beginning
        
        items = []
        for i in range(100):
            # Fetch data...
            items.append(data)
            
            # Save checkpoint every 10 items
            if i % 10 == 0:
                self.save_checkpoint({
                    "processed": i,
                    "cursor": cursor
                })
        
        # Mark completed
        self.complete_checkpoint()
        
        return items
```

### CLI Commands

#### Create a Backfill Job

```bash
python cli.py backfill create HackerNewsCollector 2024-01-01 2024-01-31
```

Output:
```
Created backfill job: backfill_HackerNewsCollector_2024-01-01_2024-01-31_20240115_143022
  Collector: HackerNewsCollector
  Date range: 2024-01-01 to 2024-01-31
  Total days: 31

Run the job with: python cli.py backfill run backfill_HackerNewsCollector_2024-01-01_2024-01-31_20240115_143022
```

#### Run a Backfill Job

```bash
python cli.py backfill run backfill_HackerNewsCollector_2024-01-01_2024-01-31_20240115_143022 --chunk-days 7
```

Options:
- `--chunk-days N`: Process N days at a time (default: 1)
- `--continue-on-error`: Continue processing even if errors occur

#### List Backfill Jobs

```bash
# List all jobs
python cli.py backfill list

# Filter by collector
python cli.py backfill list --collector HackerNewsCollector

# Filter by status
python cli.py backfill list --status running
```

#### Check Job Status

```bash
python cli.py backfill status backfill_HackerNewsCollector_2024-01-01_2024-01-31_20240115_143022
```

Output:
```
Backfill Job: backfill_HackerNewsCollector_2024-01-01_2024-01-31_20240115_143022
============================================================
Collector: HackerNewsCollector
Date range: 2024-01-01 to 2024-01-31
Status: running
Items processed: 1250
Created: 2024-01-15T14:30:22.123456
Started: 2024-01-15T14:30:25.789012

Checkpoint:
  Status: active
  Updated: 2024-01-15T14:35:10.234567
  Error count: 0
  Current date: 2024-01-15
  Processed dates: 15
```

#### Checkpoint Management

```bash
# List active checkpoints
python cli.py checkpoint list

# Filter by collector
python cli.py checkpoint list --collector HackerNewsCollector

# Clean up old checkpoints (older than 7 days)
python cli.py checkpoint cleanup --days 7
```

#### Database Statistics

```bash
# All collectors
python cli.py stats

# Specific collector
python cli.py stats --collector HackerNewsCollector
```

## Database Schema

### Checkpoints Table

```sql
CREATE TABLE checkpoints (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL UNIQUE,
    collector_name TEXT NOT NULL,
    created_at DATETIME NOT NULL,
    updated_at DATETIME NOT NULL,
    status TEXT CHECK(status IN ('active', 'completed', 'failed')),
    progress_data TEXT NOT NULL,  -- JSON blob
    error_count INTEGER DEFAULT 0,
    last_error TEXT
);
```

### Backfill Jobs Table

```sql
CREATE TABLE backfill_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL UNIQUE,
    collector_name TEXT NOT NULL,
    start_date DATE NOT NULL,
    end_date DATE NOT NULL,
    created_at DATETIME NOT NULL,
    started_at DATETIME,
    finished_at DATETIME,
    status TEXT CHECK(status IN ('pending', 'running', 'completed', 'failed', 'paused')),
    items_processed INTEGER DEFAULT 0,
    checkpoint_id INTEGER REFERENCES checkpoints(id)
);
```

## Error Handling

### Automatic Recovery

The system automatically handles common failure scenarios:

1. **Keyboard Interrupt (Ctrl-C)**: Pauses the job, saves checkpoint
2. **Network Errors**: Records error, continues if `--continue-on-error` is set
3. **Crashes**: Checkpoint data is saved to disk, can resume manually

### Manual Recovery

```bash
# List active checkpoints
python cli.py checkpoint list

# Resume from a paused/failed job
python cli.py backfill run <job_id>
```

### Error Tracking

Checkpoints track:
- Error count (number of errors encountered)
- Last error message
- Last update timestamp

Access via checkpoint data:
```python
checkpoint = checkpoint_manager.get_checkpoint(job_id)
print(f"Errors: {checkpoint['error_count']}")
print(f"Last error: {checkpoint['last_error']}")
```

## Best Practices

### Checkpoint Frequency

- Save checkpoints after processing significant chunks (e.g., every 10-100 items)
- Balance between overhead and recovery granularity
- More frequent checkpoints = finer recovery but higher overhead

### Date Range Chunking

- Use `--chunk-days` to control memory usage
- Smaller chunks = more frequent checkpoints = better recovery
- Larger chunks = fewer database writes = faster processing

### Concurrent Jobs

- Each backfill job has a unique job_id
- Multiple jobs can run concurrently
- Database handles thread safety automatically

### Cleanup

- Run `checkpoint cleanup` periodically to remove old data
- Default retention: 7 days for completed/failed checkpoints
- Active checkpoints are never cleaned up automatically

## Testing

Run the test suite:

```bash
# All tests
pytest tests/

# Specific test files
pytest tests/test_checkpoint.py
pytest tests/test_backfill.py
pytest tests/test_database.py

# Verbose output
pytest tests/ -v

# With coverage
pytest tests/ --cov=storage --cov-report=html
```

## Examples

### Example 1: Resumable RSS Collection

```python
from collectors.rss import RSSCollector
from storage import Database, CheckpointManager
from storage.checkpoint import CheckpointableCollector

class ResumableRSSCollector(RSSCollector, CheckpointableCollector):
    def __init__(self, feed_url, checkpoint_manager, job_id=None, **kwargs):
        RSSCollector.__init__(self, feed_url=feed_url, **kwargs)
        CheckpointableCollector.__init__(self, checkpoint_manager, job_id)
    
    def fetch(self):
        # Resume from checkpoint if exists
        if self.checkpoint_data:
            processed_guids = set(self.checkpoint_data.get("processed_guids", []))
        else:
            processed_guids = set()
        
        # Fetch feed
        feed = feedparser.parse(self.feed_url)
        new_items = []
        
        for entry in feed.entries:
            if entry.id not in processed_guids:
                new_items.append(entry)
                processed_guids.add(entry.id)
                
                # Checkpoint every 10 items
                if len(new_items) % 10 == 0:
                    self.save_checkpoint({
                        "processed_guids": list(processed_guids),
                        "count": len(processed_guids)
                    })
        
        self.complete_checkpoint()
        return new_items
```

### Example 2: GitHub Issues Backfill

```python
from datetime import date, timedelta
from storage import Database, CheckpointManager
from storage.backfill import BackfillManager

# Initialize
db = Database()
checkpoint_manager = CheckpointManager(db)
backfill_manager = BackfillManager(db, checkpoint_manager)

# Create backfill job for last 30 days
end_date = date.today() - timedelta(days=1)
start_date = end_date - timedelta(days=30)

job_id = backfill_manager.create_backfill_job(
    "GitHubCollector",
    start_date,
    end_date
)

# Run via CLI
# python cli.py backfill run <job_id> --chunk-days 7
```

## Troubleshooting

### Job Stuck in "Running" State

```bash
# Check checkpoint status
python cli.py checkpoint list

# If process died, manually pause it
sqlite3 data/information_bot.db "UPDATE backfill_jobs SET status='paused' WHERE job_id='<job_id>'"

# Resume
python cli.py backfill run <job_id>
```

### Checkpoint Not Updating

- Check for exceptions in collector code
- Verify database is not locked
- Check disk space

### High Error Count

```bash
# Check checkpoint details
python cli.py backfill status <job_id>

# View last error
sqlite3 data/information_bot.db "SELECT last_error FROM checkpoints WHERE job_id='<job_id>'"
```

## Performance Considerations

- **Thread Safety**: All operations are thread-safe via thread-local connections
- **Indexing**: Proper indexes on job_id, status, and dates
- **Deduplication**: SHA-256 hashing for result deduplication
- **Batch Inserts**: Use `executemany()` for bulk operations

## Future Enhancements

- [ ] Add retry logic with exponential backoff
- [ ] Support for distributed backfill across multiple workers
- [ ] Web dashboard for monitoring jobs
- [ ] Metrics and alerting integration
- [ ] S3/remote storage for checkpoints

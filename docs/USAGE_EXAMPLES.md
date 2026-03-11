# Usage Examples

This document provides practical examples of using the checkpoint and backfill system.

## Quick Start

### 1. Install Dependencies

```bash
pip install -r requirements.txt
```

### 2. Run Tests

```bash
pytest tests/ -v
```

## Example 1: Basic Backfill Job

Create and run a backfill job for the last 7 days:

```bash
# Create a backfill job
python cli.py backfill create RSSCollector 2024-01-01 2024-01-07

# Output:
# Created backfill job: backfill_RSSCollector_2024-01-01_2024-01-07_20240115_143022_a1b2c3d4
#   Collector: RSSCollector
#   Date range: 2024-01-01 to 2024-01-07
#   Total days: 7
#
# Run the job with: python cli.py backfill run backfill_RSSCollector_2024-01-01_2024-01-07_20240115_143022_a1b2c3d4

# Run the job
python cli.py backfill run backfill_RSSCollector_2024-01-01_2024-01-07_20240115_143022_a1b2c3d4
```

## Example 2: Backfill with Chunking

For large date ranges, use chunking to process data in batches:

```bash
# Create a 30-day backfill job
python cli.py backfill create HackerNewsCollector 2024-01-01 2024-01-31

# Run with 7-day chunks
python cli.py backfill run <job_id> --chunk-days 7

# This will process:
# - 2024-01-01 to 2024-01-07
# - 2024-01-08 to 2024-01-14
# - 2024-01-15 to 2024-01-21
# - 2024-01-22 to 2024-01-28
# - 2024-01-29 to 2024-01-31
```

## Example 3: Pause and Resume

```bash
# Start a backfill job
python cli.py backfill run <job_id>

# Press Ctrl-C to pause
# Job is automatically paused and checkpoint is saved

# Check status
python cli.py backfill status <job_id>

# Resume from where it left off
python cli.py backfill run <job_id>
```

## Example 4: Monitoring Jobs

```bash
# List all backfill jobs
python cli.py backfill list

# Filter by collector
python cli.py backfill list --collector RSSCollector

# Filter by status
python cli.py backfill list --status running

# Check detailed status
python cli.py backfill status <job_id>
```

## Example 5: Checkpoint Management

```bash
# List active checkpoints
python cli.py checkpoint list

# Filter by collector
python cli.py checkpoint list --collector HackerNewsCollector

# Clean up old checkpoints (older than 7 days)
python cli.py checkpoint cleanup --days 7
```

## Example 6: Database Statistics

```bash
# View overall statistics
python cli.py stats

# Output:
# Database Statistics
# ============================================================
# Total runs: 150
# Successful runs: 142
# Failed runs: 8
# Average duration: 2.45s

# Filter by collector
python cli.py stats --collector RSSCollector
```

## Example 7: Error Handling

```bash
# Run with continue-on-error flag
python cli.py backfill run <job_id> --continue-on-error

# This will:
# - Continue processing even if some dates fail
# - Track errors in the checkpoint
# - Still mark the job as completed if it reaches the end

# Check error details
python cli.py backfill status <job_id>
```

## Example 8: Creating a Checkpointable Collector

```python
#!/usr/bin/env python3
"""
Example: Checkpointable RSS Collector

This collector supports resuming from interruptions.
"""

from collectors.rss import RSSCollector
from storage import Database, CheckpointManager
from storage.checkpoint import CheckpointableCollector


class CheckpointableRSSCollector(RSSCollector, CheckpointableCollector):
    """RSS Collector with checkpoint support."""
    
    def __init__(
        self,
        feed_url: str,
        checkpoint_manager: CheckpointManager,
        job_id: str = None,
        **kwargs
    ):
        RSSCollector.__init__(self, feed_url=feed_url, **kwargs)
        CheckpointableCollector.__init__(self, checkpoint_manager, job_id)
    
    def fetch(self):
        """Fetch with checkpoint support."""
        import feedparser
        
        # Load checkpoint data if resuming
        if self.checkpoint_data:
            processed_guids = set(self.checkpoint_data.get("processed_guids", []))
            print(f"Resuming: {len(processed_guids)} items already processed")
        else:
            processed_guids = set()
            print("Starting fresh collection")
        
        # Fetch feed
        feed = feedparser.parse(self.feed_url)
        all_items = []
        new_items = 0
        
        for i, entry in enumerate(feed.entries):
            if entry.id not in processed_guids:
                all_items.append(entry)
                processed_guids.add(entry.id)
                new_items += 1
                
                # Checkpoint every 10 items
                if new_items % 10 == 0:
                    self.save_checkpoint({
                        "processed_guids": list(processed_guids),
                        "total_processed": len(processed_guids),
                        "new_in_this_run": new_items
                    })
                    print(f"Checkpoint saved: {len(processed_guids)} total items")
        
        # Mark as completed
        self.complete_checkpoint()
        print(f"Completed: {new_items} new items collected")
        
        return all_items


if __name__ == "__main__":
    # Initialize
    db = Database("data/information_bot.db")
    checkpoint_manager = CheckpointManager(db)
    
    # Create collector
    collector = CheckpointableRSSCollector(
        feed_url="https://hnrss.org/frontpage",
        checkpoint_manager=checkpoint_manager,
        # job_id="my_rss_job_123"  # Uncomment to resume specific job
    )
    
    # Run
    result = collector.run()
    print(f"\nStatus: {result.status}")
    if result.status == "success":
        print(f"Items collected: {result.count}")
```

## Example 9: Programmatic Backfill

```python
#!/usr/bin/env python3
"""
Example: Programmatic backfill execution

Run a backfill job from Python code.
"""

from datetime import date, timedelta
from storage import Database, CheckpointManager
from storage.backfill import BackfillManager


def run_backfill(collector_name: str, days_back: int = 30):
    """Run a backfill job for the last N days."""
    
    # Initialize
    db = Database("data/information_bot.db")
    checkpoint_manager = CheckpointManager(db)
    backfill_manager = BackfillManager(db, checkpoint_manager)
    
    # Calculate date range
    end_date = date.today() - timedelta(days=1)
    start_date = end_date - timedelta(days=days_back)
    
    print(f"Creating backfill job for {collector_name}")
    print(f"Date range: {start_date} to {end_date}")
    
    # Create job
    job_id = backfill_manager.create_backfill_job(
        collector_name,
        start_date,
        end_date
    )
    
    print(f"Job created: {job_id}")
    
    # Start job
    backfill_manager.start_backfill_job(job_id)
    
    # Get date ranges (process 7 days at a time)
    date_ranges = backfill_manager.get_date_ranges(
        start_date,
        end_date,
        chunk_days=7
    )
    
    total_items = 0
    
    for chunk_start, chunk_end in date_ranges:
        print(f"\nProcessing {chunk_start} to {chunk_end}...")
        
        try:
            # Here you would run your collector for this date range
            # For example:
            # collector = YourCollector(start_date=chunk_start, end_date=chunk_end)
            # result = collector.run()
            
            # Simulate processing
            items_in_chunk = 100  # Replace with actual count
            total_items += items_in_chunk
            
            # Update progress
            backfill_manager.update_backfill_progress(
                job_id,
                chunk_end,
                total_items
            )
            
            print(f"  ✓ Processed {items_in_chunk} items")
            
        except Exception as e:
            print(f"  ✗ Error: {e}")
            backfill_manager.fail_backfill_job(job_id, str(e))
            raise
    
    # Mark as completed
    backfill_manager.complete_backfill_job(job_id)
    
    print(f"\nBackfill completed!")
    print(f"Total items: {total_items}")
    print(f"Job ID: {job_id}")


if __name__ == "__main__":
    run_backfill("HackerNewsCollector", days_back=30)
```

## Example 10: Concurrent Backfill Jobs

```python
#!/usr/bin/env python3
"""
Example: Run multiple backfill jobs concurrently

This shows how to run multiple collectors in parallel.
"""

import threading
from datetime import date, timedelta
from storage import Database, CheckpointManager
from storage.backfill import BackfillManager


def run_collector_backfill(collector_name: str, start_date: date, end_date: date):
    """Run backfill for a single collector."""
    # Each thread needs its own database connection
    db = Database("data/information_bot.db")
    checkpoint_manager = CheckpointManager(db)
    backfill_manager = BackfillManager(db, checkpoint_manager)
    
    job_id = backfill_manager.create_backfill_job(
        collector_name,
        start_date,
        end_date
    )
    
    print(f"[{collector_name}] Job created: {job_id}")
    
    # Run the job
    # (In real implementation, you'd call the actual collector here)
    backfill_manager.start_backfill_job(job_id)
    
    # Simulate processing...
    # In real code, this would run your collector
    
    backfill_manager.complete_backfill_job(job_id)
    print(f"[{collector_name}] Job completed: {job_id}")


def main():
    """Run multiple backfill jobs concurrently."""
    end_date = date.today() - timedelta(days=1)
    start_date = end_date - timedelta(days=7)
    
    collectors = [
        "RSSCollector",
        "HackerNewsCollector",
        "GitHubCollector"
    ]
    
    threads = []
    
    for collector_name in collectors:
        thread = threading.Thread(
            target=run_collector_backfill,
            args=(collector_name, start_date, end_date)
        )
        threads.append(thread)
        thread.start()
    
    # Wait for all to complete
    for thread in threads:
        thread.join()
    
    print("\nAll backfill jobs completed!")


if __name__ == "__main__":
    main()
```

## Tips and Best Practices

### 1. Checkpoint Frequency
- Save checkpoints frequently enough to minimize rework on failure
- But not so frequently that it impacts performance
- Good rule: checkpoint every 10-100 items or every 10-60 seconds

### 2. Date Range Sizing
- Use smaller chunks for unreliable data sources
- Use larger chunks for stable, fast sources
- Consider API rate limits when choosing chunk size

### 3. Error Handling
- Use `--continue-on-error` for best-effort backfills
- Monitor error counts via `checkpoint list`
- Investigate high error counts before marking jobs as complete

### 4. Cleanup
- Run `checkpoint cleanup` regularly (e.g., weekly cron job)
- Keep completed checkpoints for 7-30 days depending on needs
- Active checkpoints are never auto-deleted

### 5. Monitoring
- Use `backfill list --status running` to monitor active jobs
- Check `stats` command regularly for system health
- Set up alerts for high failure rates

### 6. Performance
- Process multiple collectors concurrently when possible
- Use appropriate chunk sizes for your data volume
- Consider database location (SSD vs HDD) for better performance

## Common Issues

### Job appears stuck
```bash
# Check if process is actually running
ps aux | grep cli.py

# Check last checkpoint update time
python cli.py backfill status <job_id>

# If stuck, pause and resume
sqlite3 data/information_bot.db "UPDATE backfill_jobs SET status='paused' WHERE job_id='<job_id>'"
python cli.py backfill run <job_id>
```

### Out of disk space
```bash
# Clean up old checkpoints
python cli.py checkpoint cleanup --days 3

# Check database size
du -h data/information_bot.db

# Consider archiving old data
sqlite3 data/information_bot.db "DELETE FROM results WHERE run_id IN (SELECT id FROM runs WHERE started_at < datetime('now', '-90 days'))"
```

### High error rate
```bash
# Check specific errors
python cli.py backfill status <job_id>

# Pause job to investigate
sqlite3 data/information_bot.db "UPDATE backfill_jobs SET status='paused' WHERE job_id='<job_id>'"

# Fix issue, then resume
python cli.py backfill run <job_id>
```

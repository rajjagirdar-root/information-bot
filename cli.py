#!/usr/bin/env python3
"""
Information Bot CLI

Command-line interface for managing data collection, backfill operations,
checkpoint recovery, and serving the HTTP API.
"""

import argparse
import importlib
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

from storage import Database, CheckpointManager
from storage.backfill import BackfillManager

# Strict allowlist — only these collector module names may be dynamically
# imported.  This prevents arbitrary __import__ / code-execution via
# user-controlled collector_name values stored in the database.
_ALLOWED_COLLECTORS: frozenset = frozenset({"hn", "rss", "github"})


def parse_date(date_str: str) -> date:
    """Parse date string in YYYY-MM-DD format."""
    try:
        return datetime.strptime(date_str, "%Y-%m-%d").date()
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"Invalid date format: {date_str}. Use YYYY-MM-DD."
        )


def cmd_backfill_create(args):
    """Create a new backfill job."""
    db = Database(args.db)
    checkpoint_manager = CheckpointManager(db)
    backfill_manager = BackfillManager(db, checkpoint_manager)
    
    start_date = parse_date(args.start_date)
    end_date = parse_date(args.end_date)
    
    try:
        job_id = backfill_manager.create_backfill_job(
            args.collector,
            start_date,
            end_date
        )
        print(f"Created backfill job: {job_id}")
        print(f"  Collector: {args.collector}")
        print(f"  Date range: {start_date} to {end_date}")
        print(f"  Total days: {(end_date - start_date).days + 1}")
        print(f"\nRun the job with: python cli.py backfill run {job_id}")
    except Exception as e:
        print(f"Error creating backfill job: {e}", file=sys.stderr)
        sys.exit(1)


def cmd_backfill_run(args):
    """Run or resume a backfill job."""
    db = Database(args.db)
    checkpoint_manager = CheckpointManager(db)
    backfill_manager = BackfillManager(db, checkpoint_manager)
    
    # Get job details
    job = backfill_manager.get_backfill_job(args.job_id)
    if not job:
        print(f"Job not found: {args.job_id}", file=sys.stderr)
        sys.exit(1)
    
    # Check if resuming
    resuming = job["status"] in ["paused", "running"]
    
    print(f"{'Resuming' if resuming else 'Starting'} backfill job: {args.job_id}")
    print(f"  Collector: {job['collector_name']}")
    print(f"  Status: {job['status']}")
    
    if resuming:
        resume_info = backfill_manager.get_resumable_job(args.job_id)
        if resume_info:
            print(f"  Progress: {resume_info['items_processed']} items")
            print(f"  Current date: {resume_info['current_date']}")
    
    # Import and run collector — allowlist enforced before any import
    try:
        collector_key = job['collector_name'].lower()
        if collector_key not in _ALLOWED_COLLECTORS:
            print(f"Error: unknown collector '{collector_key}'", file=sys.stderr)
            sys.exit(1)
        collector_module = importlib.import_module(f"collectors.{collector_key}")
        collector_class = getattr(collector_module, job['collector_name'])
        
        # Start the job
        if job["status"] == "pending":
            backfill_manager.start_backfill_job(args.job_id)
        elif job["status"] == "paused":
            backfill_manager.resume_backfill_job(args.job_id)
        
        # Get checkpoint data
        checkpoint = checkpoint_manager.get_checkpoint(args.job_id)
        if not checkpoint:
            print("Error: Checkpoint not found", file=sys.stderr)
            sys.exit(1)
        
        progress_data = checkpoint["progress_data"]
        current_date = date.fromisoformat(progress_data["current_date"])
        end_date = date.fromisoformat(progress_data["end_date"])
        
        # Process date range
        date_ranges = backfill_manager.get_date_ranges(
            current_date,
            end_date,
            chunk_days=args.chunk_days
        )
        
        total_items = progress_data["items_processed"]
        
        print(f"\nProcessing {len(date_ranges)} date ranges...")
        
        for start, end in date_ranges:
            print(f"\n[{start} to {end}]", end=" ")
            
            try:
                # Run collector for this date range
                collector = collector_class(
                    metadata={
                        "backfill_job_id": args.job_id,
                        "start_date": start.isoformat(),
                        "end_date": end.isoformat()
                    }
                )
                
                result = collector.run()
                
                if result.status == "success" and result.data:
                    # Store results
                    run_id = db.create_run(
                        job['collector_name'],
                        metadata={"backfill": True, "job_id": args.job_id}
                    )
                    
                    inserted = db.insert_results(run_id, result.data)
                    total_items += inserted
                    
                    db.update_run_status(run_id, "success")
                    
                    print(f"✓ {inserted} items")
                    
                    # Update progress
                    backfill_manager.update_backfill_progress(
                        args.job_id,
                        end,  # Use end date as current
                        total_items
                    )
                else:
                    print(f"✗ {result.error if result.error else 'No data'}")
                    
            except KeyboardInterrupt:
                print("\n\nInterrupted by user")
                backfill_manager.pause_backfill_job(args.job_id)
                print(f"Job paused. Resume with: python cli.py backfill run {args.job_id}")
                sys.exit(0)
            except Exception as e:
                print(f"✗ Error: {e}")
                if not args.continue_on_error:
                    backfill_manager.fail_backfill_job(args.job_id, str(e))
                    sys.exit(1)
        
        # Mark as completed
        backfill_manager.complete_backfill_job(args.job_id)
        print(f"\n\nBackfill completed!")
        print(f"  Total items: {total_items}")
        
    except Exception as e:
        print(f"\nError running backfill: {e}", file=sys.stderr)
        backfill_manager.fail_backfill_job(args.job_id, str(e))
        sys.exit(1)


def cmd_backfill_list(args):
    """List backfill jobs."""
    db = Database(args.db)
    checkpoint_manager = CheckpointManager(db)
    backfill_manager = BackfillManager(db, checkpoint_manager)
    
    jobs = backfill_manager.list_backfill_jobs(
        collector_name=args.collector,
        status=args.status
    )
    
    if not jobs:
        print("No backfill jobs found")
        return
    
    print(f"Found {len(jobs)} backfill job(s):\n")
    
    for job in jobs:
        print(f"Job ID: {job['job_id']}")
        print(f"  Collector: {job['collector_name']}")
        print(f"  Date range: {job['start_date']} to {job['end_date']}")
        print(f"  Status: {job['status']}")
        print(f"  Items processed: {job['items_processed']}")
        print(f"  Created: {job['created_at']}")
        
        if job['started_at']:
            print(f"  Started: {job['started_at']}")
        if job['finished_at']:
            print(f"  Finished: {job['finished_at']}")
        
        print()


def cmd_backfill_status(args):
    """Show detailed status of a backfill job."""
    db = Database(args.db)
    checkpoint_manager = CheckpointManager(db)
    backfill_manager = BackfillManager(db, checkpoint_manager)
    
    job = backfill_manager.get_backfill_job(args.job_id)
    if not job:
        print(f"Job not found: {args.job_id}", file=sys.stderr)
        sys.exit(1)
    
    print(f"Backfill Job: {job['job_id']}")
    print(f"{'=' * 60}")
    print(f"Collector: {job['collector_name']}")
    print(f"Date range: {job['start_date']} to {job['end_date']}")
    print(f"Status: {job['status']}")
    print(f"Items processed: {job['items_processed']}")
    print(f"Created: {job['created_at']}")
    
    if job['started_at']:
        print(f"Started: {job['started_at']}")
    if job['finished_at']:
        print(f"Finished: {job['finished_at']}")
    
    # Checkpoint info
    checkpoint = job.get('checkpoint')
    if checkpoint:
        print(f"\nCheckpoint:")
        print(f"  Status: {checkpoint['status']}")
        print(f"  Updated: {checkpoint['updated_at']}")
        print(f"  Error count: {checkpoint['error_count']}")
        
        progress_data = checkpoint['progress_data']
        print(f"  Current date: {progress_data.get('current_date')}")
        print(f"  Processed dates: {len(progress_data.get('processed_dates', []))}")
        
        if checkpoint.get('last_error'):
            print(f"  Last error: {checkpoint['last_error']}")


def cmd_checkpoint_list(args):
    """List checkpoints."""
    db = Database(args.db)
    checkpoint_manager = CheckpointManager(db)
    
    checkpoints = checkpoint_manager.list_active_checkpoints(
        collector_name=args.collector
    )
    
    if not checkpoints:
        print("No active checkpoints found")
        return
    
    print(f"Found {len(checkpoints)} active checkpoint(s):\n")
    
    for checkpoint in checkpoints:
        print(f"Job ID: {checkpoint['job_id']}")
        print(f"  Collector: {checkpoint['collector_name']}")
        print(f"  Status: {checkpoint['status']}")
        print(f"  Created: {checkpoint['created_at']}")
        print(f"  Updated: {checkpoint['updated_at']}")
        print(f"  Error count: {checkpoint['error_count']}")
        
        progress = checkpoint['progress_data']
        print(f"  Progress: {progress.get('items_processed', 0)} items")
        
        if checkpoint.get('last_error'):
            print(f"  Last error: {checkpoint['last_error']}")
        
        print()


def cmd_checkpoint_cleanup(args):
    """Clean up old checkpoints."""
    db = Database(args.db)
    checkpoint_manager = CheckpointManager(db)
    
    deleted = checkpoint_manager.cleanup_old_checkpoints(days=args.days)
    print(f"Cleaned up {deleted} old checkpoint(s)")


def cmd_serve(args):
    """Start the HTTP API server."""
    import signal

    try:
        from api.server import APIServer
    except ImportError as exc:
        print(f"Error: FastAPI dependencies not installed. Run: pip install fastapi uvicorn\n{exc}", file=sys.stderr)
        sys.exit(1)

    host = args.host
    port = args.port

    if port is None:
        port = 8080
        try:
            import yaml
            config_path = Path(args.config)
            if config_path.exists():
                with open(config_path) as f:
                    cfg = yaml.safe_load(f) or {}
                port = cfg.get("api", {}).get("port", port)
        except Exception:
            pass

    print(f"Starting Information Bot API on {host}:{port}")
    print("Press Ctrl+C to stop.")

    server = APIServer(host=host, port=port)
    import threading
    stop_event = threading.Event()

    def _handle_signal(signum, frame):
        print("\nShutting down API server...")
        stop_event.set()

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    server.start()
    stop_event.wait()
    server.stop()


def cmd_bot_status(args):
    """Show scheduler state and next run times per collector."""
    from config.config import load_config, ConfigError
    from bot.scheduler import BotScheduler

    try:
        config = load_config(args.config)
    except (ConfigError, FileNotFoundError) as e:
        print(f"Error loading config: {e}", file=sys.stderr)
        sys.exit(1)

    scheduler = BotScheduler(config=config)
    scheduler.start()

    status = scheduler.get_status()
    enabled = config.get_enabled_collectors()

    print("Bot Scheduler Status")
    print("=" * 60)
    print(f"Running: {status['running']}")
    print(f"Enabled collectors: {len(enabled)}")
    print()

    if not status["jobs"]:
        print("No scheduled jobs registered.")
    else:
        print(f"{'Collector':<20} {'Schedule':<20} {'Next Run'}")
        print("-" * 70)
        for job in status["jobs"]:
            collector_name = job["name"].replace("collect:", "")
            cfg = enabled.get(collector_name)
            schedule = cfg.schedule if cfg else "unknown"
            next_run = job["next_run_time"] or "N/A"
            print(f"{collector_name:<20} {schedule:<20} {next_run}")

    scheduler.stop()


def cmd_bot_run(args):
    """Immediately trigger a collector."""
    from config.config import load_config, ConfigError
    from bot.scheduler import BotScheduler

    try:
        config = load_config(args.config)
    except (ConfigError, FileNotFoundError) as e:
        print(f"Error loading config: {e}", file=sys.stderr)
        sys.exit(1)

    scheduler = BotScheduler(config=config)

    try:
        print(f"Running collector: {args.collector}")
        scheduler.run_collector(args.collector)
        print(f"Collector '{args.collector}' completed successfully.")
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f"Collector '{args.collector}' failed: {e}", file=sys.stderr)
        sys.exit(1)


def cmd_stats(args):
    """Show database statistics."""
    db = Database(args.db)
    
    stats = db.get_run_stats(script_name=args.collector)
    
    print("Database Statistics")
    print("=" * 60)
    print(f"Total runs: {stats.get('total_runs', 0)}")
    print(f"Successful runs: {stats.get('successful_runs', 0)}")
    print(f"Failed runs: {stats.get('failed_runs', 0)}")
    
    if stats.get('avg_duration_ms'):
        avg_sec = stats['avg_duration_ms'] / 1000
        print(f"Average duration: {avg_sec:.2f}s")


def cmd_dashboard(args):
    """Launch the terminal dashboard."""
    import json as _json
    from dashboard.tui import Dashboard
    from dashboard.state import DashboardState
    from collectors.dlq import InMemoryDLQ

    dlq = None
    if args.with_dlq:
        dlq = InMemoryDLQ()
        print("DLQ enabled (in-memory)")

    refresh = getattr(args, "refresh", 2.0)
    export_path = getattr(args, "export", None)

    if export_path:
        state = DashboardState(refresh_interval=refresh, dlq=dlq)
        state.force_refresh()
        data = state.export_state()
        output = _json.dumps(data, indent=2)
        if export_path == "-":
            print(output)
        else:
            from pathlib import Path
            Path(export_path).write_text(output, encoding="utf-8")
            print(f"Dashboard state exported to {export_path}")
        state._teardown_log_handler()
        return

    dashboard = Dashboard(dlq=dlq, refresh_interval=refresh)
    try:
        dashboard.run()
    except KeyboardInterrupt:
        pass
    finally:
        dashboard.stop()


def _prompt(prompt: str, default: str = "", valid: list = None, optional: bool = False) -> str:
    """Prompt the user for input with an optional default and validation."""
    display = f"{prompt} [{default}]: " if default else f"{prompt}: "
    while True:
        try:
            value = input(display).strip()
        except (KeyboardInterrupt, EOFError):
            print("\nSetup cancelled.")
            sys.exit(0)
        if not value:
            value = default
        if optional and not value:
            return value
        if value and (valid is None or value in valid):
            return value
        if valid:
            print(f"  Please enter one of: {', '.join(valid)}")
        elif not value:
            print("  Value is required.")


def _prompt_bool(prompt: str, default: bool = True) -> bool:
    """Prompt for a yes/no answer."""
    default_str = "Y/n" if default else "y/N"
    try:
        answer = input(f"{prompt} [{default_str}]: ").strip().lower()
    except (KeyboardInterrupt, EOFError):
        print("\nSetup cancelled.")
        sys.exit(0)
    if not answer:
        return default
    return answer in ("y", "yes")


_SCHEDULE_SHORTCUTS = {
    "1": ("every hour", "0 * * * *"),
    "2": ("every 6 hours", "0 */6 * * *"),
    "3": ("every 30 minutes", "*/30 * * * *"),
    "4": ("every day at midnight", "0 0 * * *"),
    "5": ("custom", None),
}


def _prompt_schedule(collector_name: str, default_cron: str) -> str:
    """Prompt the user to choose a schedule for a collector."""
    print(f"\n  Schedule for '{collector_name}':")
    for key, (label, _) in _SCHEDULE_SHORTCUTS.items():
        print(f"    {key}) {label}")
    choice = _prompt("  Choose a schedule", default="1", valid=list(_SCHEDULE_SHORTCUTS.keys()))
    label, cron = _SCHEDULE_SHORTCUTS[choice]
    if cron is None:
        cron = _prompt("  Enter cron expression (5 fields)", default=default_cron)
    print(f"  → {label} ({cron})")
    return cron


def cmd_init(args):
    """Interactive first-run setup wizard to configure collectors and write config.yaml."""
    import shutil

    config_path = Path(args.config)

    print("=" * 60)
    print("  Information Bot — Setup Wizard")
    print("=" * 60)
    print()

    if config_path.exists() and not args.force:
        print(f"  ⚠  '{config_path}' already exists.")
        overwrite = _prompt_bool("  Overwrite it?", default=False)
        if not overwrite:
            print("  Keeping existing config. Run with --force to overwrite.")
            sys.exit(0)

    # ── Database ──────────────────────────────────────────────
    print("\n── Database ──────────────────────────────────────────────")
    db_path = _prompt("Database file path", default="data/information_bot.db")

    # ── Logging ───────────────────────────────────────────────
    print("\n── Logging ───────────────────────────────────────────────")
    log_level = _prompt("Log level", default="INFO",
                        valid=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"])
    log_json = _prompt_bool("Use JSON log format (recommended for production)?", default=True)
    log_file_str = _prompt("Log file path (leave blank to log to stdout only)", default="", optional=True).strip()
    log_file = log_file_str if log_file_str else None

    # ── Collectors ────────────────────────────────────────────
    print("\n── Collectors ────────────────────────────────────────────")
    print("  Available collectors: github, hn, rss")
    print()

    collectors_cfg = {}

    # GitHub
    enable_github = _prompt_bool("Enable GitHub trending collector?", default=True)
    if enable_github:
        schedule = _prompt_schedule("github", "0 */6 * * *")
        timeout = int(_prompt("  Timeout (seconds)", default="30"))
        github_lang = _prompt("  Filter by programming language (leave blank for all)", default="", optional=True)
        github_since = _prompt("  Trending since", default="daily",
                               valid=["daily", "weekly", "monthly"])
        entry: dict = {
            "enabled": True,
            "schedule": schedule,
            "timeout": timeout,
        }
        if github_lang:
            entry["language"] = github_lang
        entry["since"] = github_since
        collectors_cfg["github"] = entry
    else:
        collectors_cfg["github"] = {"enabled": False, "schedule": "0 */6 * * *", "timeout": 30}

    # Hacker News
    print()
    enable_hn = _prompt_bool("Enable Hacker News collector?", default=True)
    if enable_hn:
        schedule = _prompt_schedule("hn", "0 * * * *")
        timeout = int(_prompt("  Timeout (seconds)", default="15"))
        hn_limit = int(_prompt("  Max stories per run", default="30"))
        collectors_cfg["hn"] = {
            "enabled": True,
            "schedule": schedule,
            "timeout": timeout,
            "limit": hn_limit,
        }
    else:
        collectors_cfg["hn"] = {"enabled": False, "schedule": "0 * * * *", "timeout": 15}

    # RSS
    print()
    enable_rss = _prompt_bool("Enable RSS feed collector?", default=True)
    if enable_rss:
        schedule = _prompt_schedule("rss", "*/30 * * * *")
        timeout = int(_prompt("  Timeout (seconds)", default="20"))
        print("  Enter RSS feed URLs (one per line, blank line when done):")
        feed_urls = []
        while True:
            try:
                url_entry = input("    URL: ").strip()
            except (KeyboardInterrupt, EOFError):
                print("\nSetup cancelled.")
                sys.exit(0)
            if not url_entry:
                break
            feed_urls.append(url_entry)
        rss_entry: dict = {
            "enabled": True,
            "schedule": schedule,
            "timeout": timeout,
        }
        if feed_urls:
            rss_entry["feeds"] = feed_urls
        collectors_cfg["rss"] = rss_entry
    else:
        collectors_cfg["rss"] = {"enabled": False, "schedule": "*/30 * * * *", "timeout": 20}

    # ── Build YAML ────────────────────────────────────────────
    import yaml  # local import to avoid hard dependency at module load

    config_data = {
        "database": {"path": db_path},
        "logging": {
            "level": log_level,
            "file": log_file,
            "json_format": log_json,
        },
        "collectors": collectors_cfg,
    }

    # Ensure parent directory exists
    config_path.parent.mkdir(parents=True, exist_ok=True)

    # Back up existing config if present
    if config_path.exists():
        backup = config_path.with_suffix(".yaml.bak")
        shutil.copy2(config_path, backup)
        print(f"\n  Backed up existing config to '{backup}'")

    with open(config_path, "w") as f:
        yaml.dump(config_data, f, default_flow_style=False, sort_keys=False, allow_unicode=True)

    # ── Summary ───────────────────────────────────────────────
    enabled_names = [name for name, cfg in collectors_cfg.items() if cfg.get("enabled")]
    print()
    print("=" * 60)
    print(f"  ✓  Config written to '{config_path}'")
    print(f"  Enabled collectors: {', '.join(enabled_names) if enabled_names else 'none'}")
    print(f"  Database: {db_path}")
    print()
    print("  Next steps:")
    print("    1. Review your config:  cat config.yaml")
    print("    2. Run a collector now: python cli.py bot run <name>")
    print("    3. Check the schedule:  python cli.py bot status")
    print("    4. View statistics:     python cli.py stats")
    print("=" * 60)


def main():
    """Main CLI entry point."""
    parser = argparse.ArgumentParser(
        description="Information Bot CLI - Manage data collection and backfill operations"
    )
    
    parser.add_argument(
        "--db",
        default="data/information_bot.db",
        help="Database file path (default: data/information_bot.db)"
    )
    
    subparsers = parser.add_subparsers(dest="command", help="Available commands")
    
    # Backfill commands
    backfill_parser = subparsers.add_parser("backfill", help="Backfill operations")
    backfill_subparsers = backfill_parser.add_subparsers(dest="subcommand")
    
    # backfill create
    create_parser = backfill_subparsers.add_parser("create", help="Create backfill job")
    create_parser.add_argument("collector", help="Collector name")
    create_parser.add_argument("start_date", help="Start date (YYYY-MM-DD)")
    create_parser.add_argument("end_date", help="End date (YYYY-MM-DD)")
    create_parser.set_defaults(func=cmd_backfill_create)
    
    # backfill run
    run_parser = backfill_subparsers.add_parser("run", help="Run backfill job")
    run_parser.add_argument("job_id", help="Job ID")
    run_parser.add_argument(
        "--chunk-days",
        type=int,
        default=1,
        help="Days per chunk (default: 1)"
    )
    run_parser.add_argument(
        "--continue-on-error",
        action="store_true",
        help="Continue processing on errors"
    )
    run_parser.set_defaults(func=cmd_backfill_run)
    
    # backfill list
    list_parser = backfill_subparsers.add_parser("list", help="List backfill jobs")
    list_parser.add_argument("--collector", help="Filter by collector name")
    list_parser.add_argument("--status", help="Filter by status")
    list_parser.set_defaults(func=cmd_backfill_list)
    
    # backfill status
    status_parser = backfill_subparsers.add_parser("status", help="Show job status")
    status_parser.add_argument("job_id", help="Job ID")
    status_parser.set_defaults(func=cmd_backfill_status)
    
    # Checkpoint commands
    checkpoint_parser = subparsers.add_parser("checkpoint", help="Checkpoint operations")
    checkpoint_subparsers = checkpoint_parser.add_subparsers(dest="subcommand")
    
    # checkpoint list
    cp_list_parser = checkpoint_subparsers.add_parser("list", help="List checkpoints")
    cp_list_parser.add_argument("--collector", help="Filter by collector name")
    cp_list_parser.set_defaults(func=cmd_checkpoint_list)
    
    # checkpoint cleanup
    cp_cleanup_parser = checkpoint_subparsers.add_parser("cleanup", help="Clean up old checkpoints")
    cp_cleanup_parser.add_argument(
        "--days",
        type=int,
        default=7,
        help="Delete checkpoints older than N days (default: 7)"
    )
    cp_cleanup_parser.set_defaults(func=cmd_checkpoint_cleanup)
    
    # Stats command
    stats_parser = subparsers.add_parser("stats", help="Show statistics")
    stats_parser.add_argument("--collector", help="Filter by collector name")
    stats_parser.set_defaults(func=cmd_stats)

    # Dashboard command
    dashboard_parser = subparsers.add_parser(
        "dashboard",
        help="Launch the live terminal dashboard (TUI)"
    )
    dashboard_parser.add_argument(
        "--with-dlq",
        action="store_true",
        help="Enable an in-memory Dead Letter Queue for the session"
    )
    dashboard_parser.add_argument(
        "--refresh",
        type=float,
        default=2.0,
        metavar="SECONDS",
        help="Dashboard refresh interval in seconds (default: 2.0)"
    )
    dashboard_parser.add_argument(
        "--export",
        metavar="FILE",
        default=None,
        help=(
            "Dump current dashboard state as JSON to FILE (use '-' for stdout) "
            "without launching the interactive TUI. Useful for scripting/CI."
        ),
    )
    dashboard_parser.set_defaults(func=cmd_dashboard)

    # Serve command
    serve_parser = subparsers.add_parser("serve", help="Start the HTTP API server")
    serve_parser.add_argument("--host", default="0.0.0.0", help="Bind host (default: 0.0.0.0)")
    serve_parser.add_argument("--port", type=int, default=None, dest="port", help="Bind port (default: 8080)")
    serve_parser.add_argument("--config", default="config.yaml", help="Path to config.yaml")
    serve_parser.set_defaults(func=cmd_serve)

    # Init (setup wizard) command
    init_parser = subparsers.add_parser(
        "init",
        help="Interactive first-run setup wizard — configure collectors and write config.yaml"
    )
    init_parser.add_argument(
        "--config",
        default="config.yaml",
        help="Path to write config.yaml (default: config.yaml)"
    )
    init_parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite existing config.yaml without prompting"
    )
    init_parser.set_defaults(func=cmd_init)

    # Bot commands
    bot_parser = subparsers.add_parser("bot", help="Scheduler and bot operations")
    bot_subparsers = bot_parser.add_subparsers(dest="subcommand")

    bot_status_parser = bot_subparsers.add_parser("status", help="Show scheduler state and next run times")
    bot_status_parser.add_argument("--config", default=None, help="Path to config.yaml")
    bot_status_parser.set_defaults(func=cmd_bot_status)

    bot_run_parser = bot_subparsers.add_parser("run", help="Immediately trigger a collector")
    bot_run_parser.add_argument("collector", help="Collector name to run")
    bot_run_parser.add_argument("--config", default=None, help="Path to config.yaml")
    bot_run_parser.set_defaults(func=cmd_bot_run)

    # Parse and execute
    args = parser.parse_args()
    
    if not args.command:
        parser.print_help()
        sys.exit(1)
    
    if hasattr(args, "func"):
        args.func(args)
    else:
        if args.command == "backfill":
            backfill_parser.print_help()
        elif args.command == "checkpoint":
            checkpoint_parser.print_help()
        elif args.command == "dashboard":
            dashboard_parser.print_help()
        elif args.command == "bot":
            bot_parser.print_help()
        elif args.command == "init":
            init_parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()

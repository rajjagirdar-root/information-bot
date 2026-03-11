-- Storage schema for information-bot
-- Includes tables for runs, results, errors, and checkpoints

-- Execution metadata
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    script_name TEXT NOT NULL,
    started_at DATETIME NOT NULL,
    finished_at DATETIME,
    status TEXT CHECK(status IN ('running', 'success', 'failure', 'timeout', 'checkpointed')) NOT NULL,
    duration_ms INTEGER,
    checkpoint_id INTEGER,
    metadata TEXT  -- JSON blob for additional metadata
);

-- Collected data
CREATE TABLE IF NOT EXISTS results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER REFERENCES runs(id) ON DELETE CASCADE,
    collected_at DATETIME NOT NULL,
    data TEXT NOT NULL,  -- JSON blob from collector
    item_hash TEXT,  -- Hash for deduplication
    UNIQUE(item_hash)
);

-- Error tracking
CREATE TABLE IF NOT EXISTS errors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER REFERENCES runs(id) ON DELETE CASCADE,
    error_at DATETIME NOT NULL,
    error_type TEXT NOT NULL,
    error_message TEXT NOT NULL,
    traceback TEXT
);

-- Checkpoints for resume functionality
CREATE TABLE IF NOT EXISTS checkpoints (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL UNIQUE,  -- Unique identifier for the job
    collector_name TEXT NOT NULL,
    created_at DATETIME NOT NULL,
    updated_at DATETIME NOT NULL,
    status TEXT CHECK(status IN ('active', 'completed', 'failed')) NOT NULL,
    progress_data TEXT NOT NULL,  -- JSON blob: {processed_items, cursor, date_range, etc.}
    error_count INTEGER DEFAULT 0,
    last_error TEXT
);

-- Backfill jobs tracking
CREATE TABLE IF NOT EXISTS backfill_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL UNIQUE,
    collector_name TEXT NOT NULL,
    start_date DATE NOT NULL,
    end_date DATE NOT NULL,
    created_at DATETIME NOT NULL,
    started_at DATETIME,
    finished_at DATETIME,
    status TEXT CHECK(status IN ('pending', 'running', 'completed', 'failed', 'paused')) NOT NULL,
    items_processed INTEGER DEFAULT 0,
    checkpoint_id INTEGER REFERENCES checkpoints(id)
);

-- Indexes for performance
CREATE INDEX IF NOT EXISTS idx_runs_status ON runs(status);
CREATE INDEX IF NOT EXISTS idx_runs_script_name ON runs(script_name);
CREATE INDEX IF NOT EXISTS idx_runs_started_at ON runs(started_at);
CREATE INDEX IF NOT EXISTS idx_results_run_id ON results(run_id);
CREATE INDEX IF NOT EXISTS idx_results_item_hash ON results(item_hash);
CREATE INDEX IF NOT EXISTS idx_checkpoints_job_id ON checkpoints(job_id);
CREATE INDEX IF NOT EXISTS idx_checkpoints_status ON checkpoints(status);
CREATE INDEX IF NOT EXISTS idx_backfill_jobs_status ON backfill_jobs(status);
CREATE INDEX IF NOT EXISTS idx_backfill_jobs_dates ON backfill_jobs(start_date, end_date);

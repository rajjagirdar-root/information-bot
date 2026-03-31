"""
Backfill Manager for historical data collection.

Provides functionality for backfilling data by date range with proper
pagination, checkpointing, and concurrent job handling.
"""

import json
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

from .checkpoint import CheckpointManager
from .database import Database
from .exceptions import BackfillError


class BackfillManager:
    """
    Manages backfill jobs for historical data collection.
    
    Features:
    - Date range validation and splitting
    - Automatic checkpoint creation for resumability
    - Progress tracking and reporting
    - Support for concurrent backfill jobs
    """
    
    def __init__(self, db: Database, checkpoint_manager: CheckpointManager):
        """
        Initialize backfill manager.
        
        Args:
            db: Database instance
            checkpoint_manager: CheckpointManager instance
        """
        self.db = db
        self.checkpoint_manager = checkpoint_manager
    
    def create_backfill_job(
        self,
        collector_name: str,
        start_date: date,
        end_date: date,
        job_id: Optional[str] = None
    ) -> str:
        """
        Create a new backfill job.
        
        Args:
            collector_name: Name of the collector
            start_date: Start date (inclusive)
            end_date: End date (inclusive)
            job_id: Optional job ID (generated if not provided)
            
        Returns:
            job_id
        """
        # Validate date range
        if start_date > end_date:
            raise BackfillError(f"Start date {start_date} is after end date {end_date}")
        
        if end_date > date.today():
            raise BackfillError(f"End date {end_date} cannot be in the future")
        
        # Generate job_id if not provided
        if job_id is None:
            import uuid
            timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            unique_id = str(uuid.uuid4())[:8]
            job_id = f"backfill_{collector_name}_{start_date}_{end_date}_{timestamp}_{unique_id}"
        
        now = datetime.now(timezone.utc).isoformat()
        
        try:
            # Create checkpoint for the backfill job
            checkpoint_job_id = self.checkpoint_manager.create_checkpoint(
                collector_name,
                {
                    "backfill": True,
                    "start_date": start_date.isoformat(),
                    "end_date": end_date.isoformat(),
                    "current_date": start_date.isoformat(),
                    "processed_dates": [],
                    "items_processed": 0
                },
                job_id=job_id
            )
            
            # Get checkpoint ID
            checkpoint = self.checkpoint_manager.get_checkpoint(checkpoint_job_id)
            checkpoint_id = checkpoint["id"] if checkpoint else None
            
            # Create backfill job record
            self.db.execute(
                """
                INSERT INTO backfill_jobs (job_id, collector_name, start_date, end_date,
                                          created_at, status, checkpoint_id)
                VALUES (?, ?, ?, ?, ?, 'pending', ?)
                """,
                (job_id, collector_name, start_date.isoformat(), end_date.isoformat(),
                 now, checkpoint_id)
            )
            self.db.commit()
            
            return job_id
        except Exception as e:
            raise BackfillError(f"Failed to create backfill job: {e}") from e
    
    def start_backfill_job(self, job_id: str) -> None:
        """Mark backfill job as started."""
        now = datetime.now(timezone.utc).isoformat()
        
        cursor = self.db.execute(
            """
            UPDATE backfill_jobs
            SET status = 'running', started_at = ?
            WHERE job_id = ? AND status = 'pending'
            """,
            (now, job_id)
        )
        
        if cursor.rowcount == 0:
            raise BackfillError(f"Cannot start job {job_id}: not in pending state")
        
        self.db.commit()
    
    def update_backfill_progress(
        self,
        job_id: str,
        current_date: date,
        items_processed: int
    ) -> None:
        """
        Update backfill job progress.
        
        Args:
            job_id: Job identifier
            current_date: Current date being processed
            items_processed: Number of items processed so far
        """
        # Update checkpoint
        checkpoint = self.checkpoint_manager.get_checkpoint(job_id)
        if checkpoint:
            progress_data = checkpoint["progress_data"]
            progress_data["current_date"] = current_date.isoformat()
            progress_data["items_processed"] = items_processed
            
            if current_date.isoformat() not in progress_data["processed_dates"]:
                progress_data["processed_dates"].append(current_date.isoformat())
            
            self.checkpoint_manager.update_checkpoint(job_id, progress_data)
        
        # Update backfill job
        self.db.execute(
            """
            UPDATE backfill_jobs
            SET items_processed = ?
            WHERE job_id = ?
            """,
            (items_processed, job_id)
        )
        self.db.commit()
    
    def complete_backfill_job(self, job_id: str) -> None:
        """Mark backfill job as completed."""
        now = datetime.now(timezone.utc).isoformat()
        
        self.db.execute(
            """
            UPDATE backfill_jobs
            SET status = 'completed', finished_at = ?
            WHERE job_id = ?
            """,
            (now, job_id)
        )
        self.db.commit()
        
        # Mark checkpoint as completed
        self.checkpoint_manager.mark_completed(job_id)
    
    def fail_backfill_job(self, job_id: str, error: str) -> None:
        """Mark backfill job as failed."""
        now = datetime.now(timezone.utc).isoformat()
        
        self.db.execute(
            """
            UPDATE backfill_jobs
            SET status = 'failed', finished_at = ?
            WHERE job_id = ?
            """,
            (now, job_id)
        )
        self.db.commit()
        
        # Mark checkpoint as failed
        self.checkpoint_manager.mark_failed(job_id, error)
    
    def pause_backfill_job(self, job_id: str) -> None:
        """Pause a running backfill job."""
        cursor = self.db.execute(
            """
            UPDATE backfill_jobs
            SET status = 'paused'
            WHERE job_id = ? AND status = 'running'
            """,
            (job_id,)
        )
        
        if cursor.rowcount == 0:
            raise BackfillError(f"Cannot pause job {job_id}: not in running state")
        
        self.db.commit()
    
    def resume_backfill_job(self, job_id: str) -> None:
        """Resume a paused backfill job."""
        cursor = self.db.execute(
            """
            UPDATE backfill_jobs
            SET status = 'running'
            WHERE job_id = ? AND status = 'paused'
            """,
            (job_id,)
        )
        
        if cursor.rowcount == 0:
            raise BackfillError(f"Cannot resume job {job_id}: not in paused state")
        
        self.db.commit()
    
    def get_backfill_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        """
        Get backfill job details.
        
        Args:
            job_id: Job identifier
            
        Returns:
            Job details dict or None if not found
        """
        row = self.db.fetch_one(
            """
            SELECT id, job_id, collector_name, start_date, end_date,
                   created_at, started_at, finished_at, status,
                   items_processed, checkpoint_id
            FROM backfill_jobs
            WHERE job_id = ?
            """,
            (job_id,)
        )
        
        if not row:
            return None
        
        job = dict(row)
        
        # Get checkpoint data
        checkpoint = self.checkpoint_manager.get_checkpoint(job_id)
        if checkpoint:
            job["checkpoint"] = checkpoint
        
        return job
    
    def list_backfill_jobs(
        self,
        collector_name: Optional[str] = None,
        status: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """
        List backfill jobs with optional filters.
        
        Args:
            collector_name: Optional filter by collector name
            status: Optional filter by status
            
        Returns:
            List of job dicts
        """
        conditions = []
        params = []
        
        if collector_name:
            conditions.append("collector_name = ?")
            params.append(collector_name)
        
        if status:
            conditions.append("status = ?")
            params.append(status)
        
        where_clause = "WHERE " + " AND ".join(conditions) if conditions else ""
        
        query = f"""
            SELECT id, job_id, collector_name, start_date, end_date,
                   created_at, started_at, finished_at, status,
                   items_processed, checkpoint_id
            FROM backfill_jobs
            {where_clause}
            ORDER BY created_at DESC
        """
        
        rows = self.db.fetch_all(query, tuple(params) if params else None)
        return [dict(row) for row in rows]
    
    def get_date_ranges(
        self,
        start_date: date,
        end_date: date,
        chunk_days: int = 1
    ) -> List[tuple[date, date]]:
        """
        Split date range into chunks for pagination.
        
        Args:
            start_date: Start date (inclusive)
            end_date: End date (inclusive)
            chunk_days: Number of days per chunk
            
        Returns:
            List of (start, end) date tuples
        """
        if start_date > end_date:
            raise BackfillError(f"Start date {start_date} is after end date {end_date}")
        
        ranges = []
        current = start_date
        
        while current <= end_date:
            chunk_end = min(current + timedelta(days=chunk_days - 1), end_date)
            ranges.append((current, chunk_end))
            current = chunk_end + timedelta(days=1)
        
        return ranges
    
    def get_resumable_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        """
        Get job details suitable for resuming.
        
        Args:
            job_id: Job identifier
            
        Returns:
            Dict with job details and resume information
        """
        job = self.get_backfill_job(job_id)
        if not job:
            return None
        
        if job["status"] not in ["running", "paused"]:
            return None
        
        checkpoint = job.get("checkpoint")
        if not checkpoint:
            return None
        
        progress_data = checkpoint["progress_data"]
        current_date = date.fromisoformat(progress_data["current_date"])
        end_date = date.fromisoformat(progress_data["end_date"])
        
        # Calculate remaining dates
        remaining_ranges = self.get_date_ranges(current_date, end_date)
        
        return {
            "job_id": job_id,
            "collector_name": job["collector_name"],
            "current_date": current_date,
            "end_date": end_date,
            "items_processed": progress_data["items_processed"],
            "processed_dates": progress_data["processed_dates"],
            "remaining_ranges": remaining_ranges,
            "error_count": checkpoint.get("error_count", 0)
        }

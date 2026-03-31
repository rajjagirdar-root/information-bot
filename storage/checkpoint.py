"""
Checkpoint Manager for resumable data collection jobs.

Provides state persistence for long-running ingestion jobs, enabling
graceful recovery from interruptions, crashes, or intentional pauses.
"""

import json
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from .database import Database
from .exceptions import CheckpointError


class CheckpointManager:
    """
    Manages checkpoints for resumable data collection jobs.
    
    Features:
    - Create and update checkpoints with arbitrary progress data
    - Recover interrupted jobs from last checkpoint
    - Track error counts and failure patterns
    - Support for concurrent jobs with unique job IDs
    """
    
    def __init__(self, db: Database):
        """
        Initialize checkpoint manager.
        
        Args:
            db: Database instance
        """
        self.db = db
    
    def create_checkpoint(
        self,
        collector_name: str,
        progress_data: Dict[str, Any],
        job_id: Optional[str] = None
    ) -> str:
        """
        Create a new checkpoint.
        
        Args:
            collector_name: Name of the collector
            progress_data: Dict containing progress state (e.g., cursor, processed_items)
            job_id: Optional unique job identifier (generated if not provided)
            
        Returns:
            job_id
        """
        if job_id is None:
            job_id = self._generate_job_id(collector_name)
        
        now = datetime.now(timezone.utc).isoformat()
        
        try:
            self.db.execute(
                """
                INSERT INTO checkpoints (job_id, collector_name, created_at, updated_at, 
                                       status, progress_data, error_count)
                VALUES (?, ?, ?, ?, 'active', ?, 0)
                """,
                (job_id, collector_name, now, now, json.dumps(progress_data))
            )
            self.db.commit()
            return job_id
        except Exception as e:
            raise CheckpointError(f"Failed to create checkpoint: {e}") from e
    
    def update_checkpoint(
        self,
        job_id: str,
        progress_data: Dict[str, Any],
        status: Optional[str] = None,
        error: Optional[str] = None
    ) -> None:
        """
        Update existing checkpoint.
        
        Args:
            job_id: Job identifier
            progress_data: Updated progress state
            status: Optional status update ('active', 'completed', 'failed')
            error: Optional error message to record
        """
        now = datetime.now(timezone.utc).isoformat()
        
        # Build update query dynamically
        updates = ["updated_at = ?", "progress_data = ?"]
        params: List[Any] = [now, json.dumps(progress_data)]
        
        if status:
            updates.append("status = ?")
            params.append(status)
        
        if error:
            updates.append("error_count = error_count + 1")
            updates.append("last_error = ?")
            params.append(error)
        
        params.append(job_id)
        
        try:
            query = f"UPDATE checkpoints SET {', '.join(updates)} WHERE job_id = ?"
            cursor = self.db.execute(query, tuple(params))
            
            if cursor.rowcount == 0:
                raise CheckpointError(f"Checkpoint not found: {job_id}")
            
            self.db.commit()
        except Exception as e:
            raise CheckpointError(f"Failed to update checkpoint: {e}") from e
    
    def get_checkpoint(self, job_id: str) -> Optional[Dict[str, Any]]:
        """
        Retrieve checkpoint by job ID.
        
        Args:
            job_id: Job identifier
            
        Returns:
            Checkpoint data dict or None if not found
        """
        row = self.db.fetch_one(
            """
            SELECT id, job_id, collector_name, created_at, updated_at, 
                   status, progress_data, error_count, last_error
            FROM checkpoints
            WHERE job_id = ?
            """,
            (job_id,)
        )
        
        if not row:
            return None
        
        return {
            "id": row["id"],
            "job_id": row["job_id"],
            "collector_name": row["collector_name"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "status": row["status"],
            "progress_data": json.loads(row["progress_data"]),
            "error_count": row["error_count"],
            "last_error": row["last_error"]
        }
    
    def list_active_checkpoints(
        self,
        collector_name: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """
        List all active checkpoints.
        
        Args:
            collector_name: Optional filter by collector name
            
        Returns:
            List of checkpoint dicts
        """
        if collector_name:
            query = """
                SELECT id, job_id, collector_name, created_at, updated_at,
                       status, progress_data, error_count, last_error
                FROM checkpoints
                WHERE status = 'active' AND collector_name = ?
                ORDER BY updated_at DESC
            """
            rows = self.db.fetch_all(query, (collector_name,))
        else:
            query = """
                SELECT id, job_id, collector_name, created_at, updated_at,
                       status, progress_data, error_count, last_error
                FROM checkpoints
                WHERE status = 'active'
                ORDER BY updated_at DESC
            """
            rows = self.db.fetch_all(query)
        
        return [
            {
                "id": row["id"],
                "job_id": row["job_id"],
                "collector_name": row["collector_name"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
                "status": row["status"],
                "progress_data": json.loads(row["progress_data"]),
                "error_count": row["error_count"],
                "last_error": row["last_error"]
            }
            for row in rows
        ]
    
    def delete_checkpoint(self, job_id: str) -> bool:
        """
        Delete a checkpoint.
        
        Args:
            job_id: Job identifier
            
        Returns:
            True if deleted, False if not found
        """
        cursor = self.db.execute(
            "DELETE FROM checkpoints WHERE job_id = ?",
            (job_id,)
        )
        self.db.commit()
        return cursor.rowcount > 0
    
    def cleanup_old_checkpoints(self, days: int = 7) -> int:
        """
        Clean up completed/failed checkpoints older than specified days.
        
        Args:
            days: Number of days to keep
            
        Returns:
            Number of checkpoints deleted
        """
        cursor = self.db.execute(
            """
            DELETE FROM checkpoints
            WHERE status IN ('completed', 'failed')
            AND datetime(updated_at) < datetime('now', '-' || ? || ' days')
            """,
            (days,)
        )
        self.db.commit()
        return cursor.rowcount
    
    def mark_completed(self, job_id: str) -> None:
        """Mark checkpoint as completed."""
        self.update_checkpoint(job_id, {}, status='completed')
    
    def mark_failed(self, job_id: str, error: str) -> None:
        """Mark checkpoint as failed with error message."""
        checkpoint = self.get_checkpoint(job_id)
        if checkpoint:
            progress_data = checkpoint["progress_data"]
            self.update_checkpoint(job_id, progress_data, status='failed', error=error)
    
    @staticmethod
    def _generate_job_id(collector_name: str) -> str:
        """Generate unique job ID."""
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        unique_id = str(uuid.uuid4())[:8]
        return f"{collector_name}_{timestamp}_{unique_id}"


class CheckpointableCollector:
    """
    Mixin class for collectors that support checkpointing.
    
    Usage:
        class MyCollector(BaseCollector, CheckpointableCollector):
            def fetch_with_checkpoint(self, checkpoint_data):
                # Resume from checkpoint
                pass
    """
    
    def __init__(self, checkpoint_manager: CheckpointManager, job_id: Optional[str] = None):
        """
        Initialize checkpointable collector.
        
        Args:
            checkpoint_manager: CheckpointManager instance
            job_id: Optional job ID to resume from
        """
        self.checkpoint_manager = checkpoint_manager
        self.job_id = job_id
        self.checkpoint_data: Optional[Dict[str, Any]] = None
        
        # Try to load existing checkpoint
        if job_id:
            checkpoint = checkpoint_manager.get_checkpoint(job_id)
            if checkpoint:
                self.checkpoint_data = checkpoint["progress_data"]
    
    def save_checkpoint(self, progress_data: Dict[str, Any]) -> None:
        """Save current progress as checkpoint."""
        if not self.job_id:
            self.job_id = self.checkpoint_manager.create_checkpoint(
                self.__class__.__name__,
                progress_data
            )
        else:
            self.checkpoint_manager.update_checkpoint(
                self.job_id,
                progress_data
            )
    
    def complete_checkpoint(self) -> None:
        """Mark checkpoint as completed."""
        if self.job_id:
            self.checkpoint_manager.mark_completed(self.job_id)
    
    def fail_checkpoint(self, error: str) -> None:
        """Mark checkpoint as failed."""
        if self.job_id:
            self.checkpoint_manager.mark_failed(self.job_id, error)

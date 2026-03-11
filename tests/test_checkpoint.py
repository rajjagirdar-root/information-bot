"""
Tests for checkpoint system.

Tests checkpoint creation, updates, recovery, and concurrent job handling.
"""

import json
import pytest
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path

from storage import Database, CheckpointManager
from storage.checkpoint import CheckpointableCollector
from storage.exceptions import CheckpointError


@pytest.fixture
def db():
    """Create temporary database for testing."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = f.name
    
    db = Database(db_path)
    yield db
    
    db.close()
    Path(db_path).unlink(missing_ok=True)


@pytest.fixture
def checkpoint_manager(db):
    """Create checkpoint manager."""
    return CheckpointManager(db)


class TestCheckpointBasics:
    """Test basic checkpoint operations."""
    
    def test_create_checkpoint(self, checkpoint_manager):
        """Test creating a checkpoint."""
        progress_data = {
            "processed_items": 100,
            "cursor": "page_5",
            "last_id": "abc123"
        }
        
        job_id = checkpoint_manager.create_checkpoint(
            "TestCollector",
            progress_data
        )
        
        assert job_id is not None
        assert "TestCollector" in job_id
        
        # Verify checkpoint was created
        checkpoint = checkpoint_manager.get_checkpoint(job_id)
        assert checkpoint is not None
        assert checkpoint["collector_name"] == "TestCollector"
        assert checkpoint["status"] == "active"
        assert checkpoint["progress_data"] == progress_data
        assert checkpoint["error_count"] == 0
    
    def test_create_checkpoint_with_custom_job_id(self, checkpoint_manager):
        """Test creating checkpoint with custom job ID."""
        custom_id = "my_custom_job_123"
        progress_data = {"cursor": "start"}
        
        job_id = checkpoint_manager.create_checkpoint(
            "TestCollector",
            progress_data,
            job_id=custom_id
        )
        
        assert job_id == custom_id
        
        checkpoint = checkpoint_manager.get_checkpoint(custom_id)
        assert checkpoint is not None
    
    def test_update_checkpoint(self, checkpoint_manager):
        """Test updating checkpoint progress."""
        job_id = checkpoint_manager.create_checkpoint(
            "TestCollector",
            {"processed": 0}
        )
        
        # Update progress
        checkpoint_manager.update_checkpoint(
            job_id,
            {"processed": 50, "cursor": "page_2"}
        )
        
        checkpoint = checkpoint_manager.get_checkpoint(job_id)
        assert checkpoint["progress_data"]["processed"] == 50
        assert checkpoint["progress_data"]["cursor"] == "page_2"
    
    def test_update_checkpoint_status(self, checkpoint_manager):
        """Test updating checkpoint status."""
        job_id = checkpoint_manager.create_checkpoint(
            "TestCollector",
            {"processed": 100}
        )
        
        checkpoint_manager.update_checkpoint(
            job_id,
            {"processed": 100},
            status="completed"
        )
        
        checkpoint = checkpoint_manager.get_checkpoint(job_id)
        assert checkpoint["status"] == "completed"
    
    def test_update_checkpoint_with_error(self, checkpoint_manager):
        """Test updating checkpoint with error."""
        job_id = checkpoint_manager.create_checkpoint(
            "TestCollector",
            {"processed": 50}
        )
        
        # Update with error
        checkpoint_manager.update_checkpoint(
            job_id,
            {"processed": 50},
            error="Connection timeout"
        )
        
        checkpoint = checkpoint_manager.get_checkpoint(job_id)
        assert checkpoint["error_count"] == 1
        assert checkpoint["last_error"] == "Connection timeout"
        
        # Update with another error
        checkpoint_manager.update_checkpoint(
            job_id,
            {"processed": 50},
            error="Rate limited"
        )
        
        checkpoint = checkpoint_manager.get_checkpoint(job_id)
        assert checkpoint["error_count"] == 2
        assert checkpoint["last_error"] == "Rate limited"
    
    def test_update_nonexistent_checkpoint(self, checkpoint_manager):
        """Test updating a checkpoint that doesn't exist."""
        with pytest.raises(CheckpointError, match="not found"):
            checkpoint_manager.update_checkpoint(
                "nonexistent_job",
                {"data": "value"}
            )
    
    def test_get_nonexistent_checkpoint(self, checkpoint_manager):
        """Test getting a checkpoint that doesn't exist."""
        checkpoint = checkpoint_manager.get_checkpoint("nonexistent")
        assert checkpoint is None


class TestCheckpointRecovery:
    """Test checkpoint recovery scenarios."""
    
    def test_list_active_checkpoints(self, checkpoint_manager):
        """Test listing active checkpoints."""
        # Create multiple checkpoints
        job1 = checkpoint_manager.create_checkpoint("Collector1", {"p": 1})
        job2 = checkpoint_manager.create_checkpoint("Collector2", {"p": 2})
        job3 = checkpoint_manager.create_checkpoint("Collector1", {"p": 3})
        
        # Mark one as completed
        checkpoint_manager.mark_completed(job2)
        
        # List all active
        active = checkpoint_manager.list_active_checkpoints()
        assert len(active) == 2
        
        job_ids = [cp["job_id"] for cp in active]
        assert job1 in job_ids
        assert job3 in job_ids
        assert job2 not in job_ids
    
    def test_list_active_checkpoints_filtered(self, checkpoint_manager):
        """Test listing active checkpoints with filter."""
        job1 = checkpoint_manager.create_checkpoint("Collector1", {"p": 1})
        job2 = checkpoint_manager.create_checkpoint("Collector2", {"p": 2})
        
        # Filter by collector name
        active = checkpoint_manager.list_active_checkpoints("Collector1")
        assert len(active) == 1
        assert active[0]["job_id"] == job1
    
    def test_mark_completed(self, checkpoint_manager):
        """Test marking checkpoint as completed."""
        job_id = checkpoint_manager.create_checkpoint(
            "TestCollector",
            {"processed": 100}
        )
        
        checkpoint_manager.mark_completed(job_id)
        
        checkpoint = checkpoint_manager.get_checkpoint(job_id)
        assert checkpoint["status"] == "completed"
    
    def test_mark_failed(self, checkpoint_manager):
        """Test marking checkpoint as failed."""
        job_id = checkpoint_manager.create_checkpoint(
            "TestCollector",
            {"processed": 50}
        )
        
        checkpoint_manager.mark_failed(job_id, "Fatal error occurred")
        
        checkpoint = checkpoint_manager.get_checkpoint(job_id)
        assert checkpoint["status"] == "failed"
        assert checkpoint["last_error"] == "Fatal error occurred"
        assert checkpoint["error_count"] == 1
    
    def test_delete_checkpoint(self, checkpoint_manager):
        """Test deleting a checkpoint."""
        job_id = checkpoint_manager.create_checkpoint(
            "TestCollector",
            {"data": "test"}
        )
        
        deleted = checkpoint_manager.delete_checkpoint(job_id)
        assert deleted is True
        
        checkpoint = checkpoint_manager.get_checkpoint(job_id)
        assert checkpoint is None
    
    def test_delete_nonexistent_checkpoint(self, checkpoint_manager):
        """Test deleting a checkpoint that doesn't exist."""
        deleted = checkpoint_manager.delete_checkpoint("nonexistent")
        assert deleted is False
    
    def test_cleanup_old_checkpoints(self, db, checkpoint_manager):
        """Test cleaning up old completed/failed checkpoints."""
        # Create checkpoints
        job1 = checkpoint_manager.create_checkpoint("Test", {"p": 1})
        job2 = checkpoint_manager.create_checkpoint("Test", {"p": 2})
        job3 = checkpoint_manager.create_checkpoint("Test", {"p": 3})
        
        # Mark some as completed/failed
        checkpoint_manager.mark_completed(job1)
        checkpoint_manager.mark_failed(job2, "error")
        # job3 stays active
        
        # Make them old by manually updating timestamp
        db.execute(
            """
            UPDATE checkpoints
            SET updated_at = datetime('now', '-10 days')
            WHERE job_id IN (?, ?)
            """,
            (job1, job2)
        )
        db.commit()
        
        # Cleanup old checkpoints (older than 7 days)
        deleted = checkpoint_manager.cleanup_old_checkpoints(days=7)
        assert deleted == 2
        
        # Verify only active checkpoint remains
        all_checkpoints = checkpoint_manager.list_active_checkpoints()
        assert len(all_checkpoints) == 1
        assert all_checkpoints[0]["job_id"] == job3


class TestConcurrentCheckpoints:
    """Test concurrent checkpoint handling."""
    
    def test_concurrent_checkpoint_creation(self, checkpoint_manager):
        """Test creating checkpoints concurrently."""
        results = []
        errors = []
        
        def create_checkpoint(n):
            try:
                job_id = checkpoint_manager.create_checkpoint(
                    f"Collector{n}",
                    {"thread": n}
                )
                results.append(job_id)
            except Exception as e:
                errors.append(e)
        
        # Create checkpoints from multiple threads
        threads = []
        for i in range(10):
            t = threading.Thread(target=create_checkpoint, args=(i,))
            threads.append(t)
            t.start()
        
        for t in threads:
            t.join()
        
        # All should succeed
        assert len(errors) == 0
        assert len(results) == 10
        assert len(set(results)) == 10  # All unique
    
    def test_concurrent_checkpoint_updates(self, checkpoint_manager):
        """Test updating same checkpoint concurrently."""
        job_id = checkpoint_manager.create_checkpoint(
            "TestCollector",
            {"count": 0}
        )
        
        errors = []
        
        def update_checkpoint(n):
            try:
                for i in range(10):
                    checkpoint_manager.update_checkpoint(
                        job_id,
                        {"count": n * 10 + i}
                    )
                    time.sleep(0.001)  # Small delay
            except Exception as e:
                errors.append(e)
        
        # Update from multiple threads
        threads = []
        for i in range(5):
            t = threading.Thread(target=update_checkpoint, args=(i,))
            threads.append(t)
            t.start()
        
        for t in threads:
            t.join()
        
        # Should handle concurrent updates without errors
        assert len(errors) == 0
        
        # Checkpoint should exist and have valid data
        checkpoint = checkpoint_manager.get_checkpoint(job_id)
        assert checkpoint is not None
        assert "count" in checkpoint["progress_data"]


class TestCheckpointableCollector:
    """Test CheckpointableCollector mixin."""
    
    def test_checkpointable_collector_new_job(self, checkpoint_manager):
        """Test checkpointable collector without existing checkpoint."""
        collector = CheckpointableCollector(checkpoint_manager)
        
        assert collector.job_id is None
        assert collector.checkpoint_data is None
        
        # Save checkpoint
        collector.save_checkpoint({"processed": 10})
        
        assert collector.job_id is not None
        
        # Verify checkpoint was created
        checkpoint = checkpoint_manager.get_checkpoint(collector.job_id)
        assert checkpoint is not None
        assert checkpoint["progress_data"]["processed"] == 10
    
    def test_checkpointable_collector_resume(self, checkpoint_manager):
        """Test checkpointable collector resuming from checkpoint."""
        # Create existing checkpoint
        job_id = checkpoint_manager.create_checkpoint(
            "TestCollector",
            {"processed": 50, "cursor": "page_5"}
        )
        
        # Create collector with existing job_id
        collector = CheckpointableCollector(checkpoint_manager, job_id=job_id)
        
        assert collector.job_id == job_id
        assert collector.checkpoint_data is not None
        assert collector.checkpoint_data["processed"] == 50
        assert collector.checkpoint_data["cursor"] == "page_5"
    
    def test_checkpointable_collector_complete(self, checkpoint_manager):
        """Test completing a checkpointable collector."""
        collector = CheckpointableCollector(checkpoint_manager)
        collector.save_checkpoint({"processed": 100})
        
        collector.complete_checkpoint()
        
        checkpoint = checkpoint_manager.get_checkpoint(collector.job_id)
        assert checkpoint["status"] == "completed"
    
    def test_checkpointable_collector_fail(self, checkpoint_manager):
        """Test failing a checkpointable collector."""
        collector = CheckpointableCollector(checkpoint_manager)
        collector.save_checkpoint({"processed": 50})
        
        collector.fail_checkpoint("Network error")
        
        checkpoint = checkpoint_manager.get_checkpoint(collector.job_id)
        assert checkpoint["status"] == "failed"
        assert checkpoint["last_error"] == "Network error"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])

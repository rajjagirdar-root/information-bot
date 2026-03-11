"""
Tests for backfill system.

Tests date range validation, pagination, checkpoint integration,
and concurrent job handling.
"""

import pytest
import tempfile
import threading
from datetime import date, timedelta
from pathlib import Path

from storage import Database, CheckpointManager
from storage.backfill import BackfillManager
from storage.exceptions import BackfillError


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


@pytest.fixture
def backfill_manager(db, checkpoint_manager):
    """Create backfill manager."""
    return BackfillManager(db, checkpoint_manager)


class TestBackfillJobCreation:
    """Test backfill job creation and validation."""
    
    def test_create_backfill_job(self, backfill_manager):
        """Test creating a basic backfill job."""
        start_date = date(2024, 1, 1)
        end_date = date(2024, 1, 31)
        
        job_id = backfill_manager.create_backfill_job(
            "TestCollector",
            start_date,
            end_date
        )
        
        assert job_id is not None
        assert "backfill" in job_id
        assert "TestCollector" in job_id
        
        # Verify job was created
        job = backfill_manager.get_backfill_job(job_id)
        assert job is not None
        assert job["collector_name"] == "TestCollector"
        assert job["start_date"] == start_date.isoformat()
        assert job["end_date"] == end_date.isoformat()
        assert job["status"] == "pending"
        assert job["items_processed"] == 0
    
    def test_create_backfill_job_with_custom_id(self, backfill_manager):
        """Test creating backfill job with custom ID."""
        custom_id = "my_backfill_job_123"
        start_date = date(2024, 1, 1)
        end_date = date(2024, 1, 31)
        
        job_id = backfill_manager.create_backfill_job(
            "TestCollector",
            start_date,
            end_date,
            job_id=custom_id
        )
        
        assert job_id == custom_id
        
        job = backfill_manager.get_backfill_job(custom_id)
        assert job is not None
    
    def test_create_backfill_job_creates_checkpoint(self, backfill_manager, checkpoint_manager):
        """Test that creating backfill job also creates checkpoint."""
        start_date = date(2024, 1, 1)
        end_date = date(2024, 1, 31)
        
        job_id = backfill_manager.create_backfill_job(
            "TestCollector",
            start_date,
            end_date
        )
        
        # Verify checkpoint exists
        checkpoint = checkpoint_manager.get_checkpoint(job_id)
        assert checkpoint is not None
        assert checkpoint["collector_name"] == "TestCollector"
        
        progress = checkpoint["progress_data"]
        assert progress["backfill"] is True
        assert progress["start_date"] == start_date.isoformat()
        assert progress["end_date"] == end_date.isoformat()
        assert progress["current_date"] == start_date.isoformat()


class TestDateRangeValidation:
    """Test date range validation."""
    
    def test_invalid_date_range_start_after_end(self, backfill_manager):
        """Test that start date after end date raises error."""
        start_date = date(2024, 2, 1)
        end_date = date(2024, 1, 1)
        
        with pytest.raises(BackfillError, match="after end date"):
            backfill_manager.create_backfill_job(
                "TestCollector",
                start_date,
                end_date
            )
    
    def test_invalid_date_range_future_date(self, backfill_manager):
        """Test that future end date raises error."""
        start_date = date.today()
        end_date = date.today() + timedelta(days=10)
        
        with pytest.raises(BackfillError, match="cannot be in the future"):
            backfill_manager.create_backfill_job(
                "TestCollector",
                start_date,
                end_date
            )
    
    def test_single_day_date_range(self, backfill_manager):
        """Test backfill job with single day range."""
        target_date = date.today() - timedelta(days=1)
        
        job_id = backfill_manager.create_backfill_job(
            "TestCollector",
            target_date,
            target_date
        )
        
        job = backfill_manager.get_backfill_job(job_id)
        assert job["start_date"] == target_date.isoformat()
        assert job["end_date"] == target_date.isoformat()
    
    def test_get_date_ranges_single_day_chunks(self, backfill_manager):
        """Test splitting date range into single-day chunks."""
        start_date = date(2024, 1, 1)
        end_date = date(2024, 1, 5)
        
        ranges = backfill_manager.get_date_ranges(start_date, end_date, chunk_days=1)
        
        assert len(ranges) == 5
        assert ranges[0] == (date(2024, 1, 1), date(2024, 1, 1))
        assert ranges[1] == (date(2024, 1, 2), date(2024, 1, 2))
        assert ranges[4] == (date(2024, 1, 5), date(2024, 1, 5))
    
    def test_get_date_ranges_multi_day_chunks(self, backfill_manager):
        """Test splitting date range into multi-day chunks."""
        start_date = date(2024, 1, 1)
        end_date = date(2024, 1, 10)
        
        ranges = backfill_manager.get_date_ranges(start_date, end_date, chunk_days=3)
        
        assert len(ranges) == 4
        assert ranges[0] == (date(2024, 1, 1), date(2024, 1, 3))
        assert ranges[1] == (date(2024, 1, 4), date(2024, 1, 6))
        assert ranges[2] == (date(2024, 1, 7), date(2024, 1, 9))
        assert ranges[3] == (date(2024, 1, 10), date(2024, 1, 10))  # Partial last chunk
    
    def test_get_date_ranges_invalid(self, backfill_manager):
        """Test that invalid date range raises error."""
        start_date = date(2024, 2, 1)
        end_date = date(2024, 1, 1)
        
        with pytest.raises(BackfillError, match="after end date"):
            backfill_manager.get_date_ranges(start_date, end_date)


class TestBackfillJobLifecycle:
    """Test backfill job state transitions."""
    
    def test_start_backfill_job(self, backfill_manager):
        """Test starting a backfill job."""
        start_date = date(2024, 1, 1)
        end_date = date(2024, 1, 31)
        
        job_id = backfill_manager.create_backfill_job(
            "TestCollector",
            start_date,
            end_date
        )
        
        backfill_manager.start_backfill_job(job_id)
        
        job = backfill_manager.get_backfill_job(job_id)
        assert job["status"] == "running"
        assert job["started_at"] is not None
    
    def test_start_non_pending_job(self, backfill_manager):
        """Test that starting non-pending job raises error."""
        start_date = date(2024, 1, 1)
        end_date = date(2024, 1, 31)
        
        job_id = backfill_manager.create_backfill_job(
            "TestCollector",
            start_date,
            end_date
        )
        
        backfill_manager.start_backfill_job(job_id)
        
        # Try to start again
        with pytest.raises(BackfillError, match="not in pending state"):
            backfill_manager.start_backfill_job(job_id)
    
    def test_update_backfill_progress(self, backfill_manager, checkpoint_manager):
        """Test updating backfill progress."""
        start_date = date(2024, 1, 1)
        end_date = date(2024, 1, 31)
        
        job_id = backfill_manager.create_backfill_job(
            "TestCollector",
            start_date,
            end_date
        )
        
        backfill_manager.start_backfill_job(job_id)
        
        # Update progress
        current_date = date(2024, 1, 5)
        items_processed = 100
        
        backfill_manager.update_backfill_progress(
            job_id,
            current_date,
            items_processed
        )
        
        # Check job
        job = backfill_manager.get_backfill_job(job_id)
        assert job["items_processed"] == items_processed
        
        # Check checkpoint
        checkpoint = checkpoint_manager.get_checkpoint(job_id)
        progress = checkpoint["progress_data"]
        assert progress["current_date"] == current_date.isoformat()
        assert progress["items_processed"] == items_processed
        assert current_date.isoformat() in progress["processed_dates"]
    
    def test_complete_backfill_job(self, backfill_manager, checkpoint_manager):
        """Test completing a backfill job."""
        start_date = date(2024, 1, 1)
        end_date = date(2024, 1, 31)
        
        job_id = backfill_manager.create_backfill_job(
            "TestCollector",
            start_date,
            end_date
        )
        
        backfill_manager.start_backfill_job(job_id)
        backfill_manager.complete_backfill_job(job_id)
        
        # Check job
        job = backfill_manager.get_backfill_job(job_id)
        assert job["status"] == "completed"
        assert job["finished_at"] is not None
        
        # Check checkpoint
        checkpoint = checkpoint_manager.get_checkpoint(job_id)
        assert checkpoint["status"] == "completed"
    
    def test_fail_backfill_job(self, backfill_manager, checkpoint_manager):
        """Test failing a backfill job."""
        start_date = date(2024, 1, 1)
        end_date = date(2024, 1, 31)
        
        job_id = backfill_manager.create_backfill_job(
            "TestCollector",
            start_date,
            end_date
        )
        
        backfill_manager.start_backfill_job(job_id)
        backfill_manager.fail_backfill_job(job_id, "Connection error")
        
        # Check job
        job = backfill_manager.get_backfill_job(job_id)
        assert job["status"] == "failed"
        assert job["finished_at"] is not None
        
        # Check checkpoint
        checkpoint = checkpoint_manager.get_checkpoint(job_id)
        assert checkpoint["status"] == "failed"
        assert checkpoint["last_error"] == "Connection error"
    
    def test_pause_and_resume_job(self, backfill_manager):
        """Test pausing and resuming a backfill job."""
        start_date = date(2024, 1, 1)
        end_date = date(2024, 1, 31)
        
        job_id = backfill_manager.create_backfill_job(
            "TestCollector",
            start_date,
            end_date
        )
        
        backfill_manager.start_backfill_job(job_id)
        
        # Pause
        backfill_manager.pause_backfill_job(job_id)
        job = backfill_manager.get_backfill_job(job_id)
        assert job["status"] == "paused"
        
        # Resume
        backfill_manager.resume_backfill_job(job_id)
        job = backfill_manager.get_backfill_job(job_id)
        assert job["status"] == "running"
    
    def test_pause_non_running_job(self, backfill_manager):
        """Test that pausing non-running job raises error."""
        start_date = date(2024, 1, 1)
        end_date = date(2024, 1, 31)
        
        job_id = backfill_manager.create_backfill_job(
            "TestCollector",
            start_date,
            end_date
        )
        
        # Try to pause pending job
        with pytest.raises(BackfillError, match="not in running state"):
            backfill_manager.pause_backfill_job(job_id)
    
    def test_resume_non_paused_job(self, backfill_manager):
        """Test that resuming non-paused job raises error."""
        start_date = date(2024, 1, 1)
        end_date = date(2024, 1, 31)
        
        job_id = backfill_manager.create_backfill_job(
            "TestCollector",
            start_date,
            end_date
        )
        
        # Try to resume pending job
        with pytest.raises(BackfillError, match="not in paused state"):
            backfill_manager.resume_backfill_job(job_id)


class TestBackfillJobQueries:
    """Test backfill job listing and filtering."""
    
    def test_list_backfill_jobs(self, backfill_manager):
        """Test listing all backfill jobs."""
        start_date = date(2024, 1, 1)
        end_date = date(2024, 1, 31)
        
        job1 = backfill_manager.create_backfill_job("Collector1", start_date, end_date)
        job2 = backfill_manager.create_backfill_job("Collector2", start_date, end_date)
        
        jobs = backfill_manager.list_backfill_jobs()
        
        assert len(jobs) == 2
        job_ids = [job["job_id"] for job in jobs]
        assert job1 in job_ids
        assert job2 in job_ids
    
    def test_list_backfill_jobs_by_collector(self, backfill_manager):
        """Test filtering backfill jobs by collector name."""
        start_date = date(2024, 1, 1)
        end_date = date(2024, 1, 31)
        
        job1 = backfill_manager.create_backfill_job("Collector1", start_date, end_date)
        job2 = backfill_manager.create_backfill_job("Collector2", start_date, end_date)
        job3 = backfill_manager.create_backfill_job("Collector1", start_date, end_date)
        
        jobs = backfill_manager.list_backfill_jobs(collector_name="Collector1")
        
        assert len(jobs) == 2
        for job in jobs:
            assert job["collector_name"] == "Collector1"
    
    def test_list_backfill_jobs_by_status(self, backfill_manager):
        """Test filtering backfill jobs by status."""
        start_date = date(2024, 1, 1)
        end_date = date(2024, 1, 31)
        
        job1 = backfill_manager.create_backfill_job("Collector1", start_date, end_date)
        job2 = backfill_manager.create_backfill_job("Collector2", start_date, end_date)
        
        backfill_manager.start_backfill_job(job1)
        
        # Filter by pending
        pending_jobs = backfill_manager.list_backfill_jobs(status="pending")
        assert len(pending_jobs) == 1
        assert pending_jobs[0]["job_id"] == job2
        
        # Filter by running
        running_jobs = backfill_manager.list_backfill_jobs(status="running")
        assert len(running_jobs) == 1
        assert running_jobs[0]["job_id"] == job1
    
    def test_get_resumable_job(self, backfill_manager):
        """Test getting resumable job information."""
        start_date = date(2024, 1, 1)
        end_date = date(2024, 1, 10)
        
        job_id = backfill_manager.create_backfill_job(
            "TestCollector",
            start_date,
            end_date
        )
        
        backfill_manager.start_backfill_job(job_id)
        
        # Process some dates
        backfill_manager.update_backfill_progress(
            job_id,
            date(2024, 1, 5),
            100
        )
        
        # Pause the job
        backfill_manager.pause_backfill_job(job_id)
        
        # Get resumable info
        resume_info = backfill_manager.get_resumable_job(job_id)
        
        assert resume_info is not None
        assert resume_info["job_id"] == job_id
        assert resume_info["current_date"] == date(2024, 1, 5)
        assert resume_info["end_date"] == date(2024, 1, 10)
        assert resume_info["items_processed"] == 100
        assert len(resume_info["remaining_ranges"]) > 0


class TestConcurrentBackfillJobs:
    """Test concurrent backfill job handling."""
    
    def test_concurrent_job_creation(self, backfill_manager):
        """Test creating multiple backfill jobs concurrently."""
        start_date = date(2024, 1, 1)
        end_date = date(2024, 1, 31)
        
        results = []
        errors = []
        
        def create_job(n):
            try:
                job_id = backfill_manager.create_backfill_job(
                    f"Collector{n}",
                    start_date,
                    end_date
                )
                results.append(job_id)
            except Exception as e:
                errors.append(e)
        
        # Create jobs from multiple threads
        threads = []
        for i in range(10):
            t = threading.Thread(target=create_job, args=(i,))
            threads.append(t)
            t.start()
        
        for t in threads:
            t.join()
        
        # All should succeed
        assert len(errors) == 0
        assert len(results) == 10
        assert len(set(results)) == 10  # All unique
    
    def test_concurrent_progress_updates(self, backfill_manager):
        """Test concurrent progress updates to same job."""
        start_date = date(2024, 1, 1)
        end_date = date(2024, 1, 31)
        
        job_id = backfill_manager.create_backfill_job(
            "TestCollector",
            start_date,
            end_date
        )
        
        backfill_manager.start_backfill_job(job_id)
        
        errors = []
        
        def update_progress(n):
            try:
                for i in range(5):
                    current_date = start_date + timedelta(days=n * 5 + i)
                    if current_date <= end_date:
                        backfill_manager.update_backfill_progress(
                            job_id,
                            current_date,
                            n * 50 + i * 10
                        )
            except Exception as e:
                errors.append(e)
        
        # Update from multiple threads
        threads = []
        for i in range(5):
            t = threading.Thread(target=update_progress, args=(i,))
            threads.append(t)
            t.start()
        
        for t in threads:
            t.join()
        
        # Should handle concurrent updates
        assert len(errors) == 0
        
        # Job should have valid state
        job = backfill_manager.get_backfill_job(job_id)
        assert job is not None
        assert job["items_processed"] > 0


if __name__ == "__main__":
    pytest.main([__file__, "-v"])

"""
Tests for database layer.

Tests database initialization, CRUD operations, and thread safety.
"""

import pytest
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path

from storage import Database
from storage.exceptions import DatabaseError, IntegrityError


@pytest.fixture
def db():
    """Create temporary database for testing."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = f.name
    
    db = Database(db_path)
    yield db
    
    db.close()
    Path(db_path).unlink(missing_ok=True)


class TestDatabaseInitialization:
    """Test database initialization and schema."""
    
    def test_database_created(self, db):
        """Test that database file is created."""
        assert db.db_path.exists()
    
    def test_schema_initialized(self, db):
        """Test that all tables are created."""
        tables = db.fetch_all(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        )
        
        table_names = [t["name"] for t in tables]
        
        assert "runs" in table_names
        assert "results" in table_names
        assert "errors" in table_names
        assert "checkpoints" in table_names
        assert "backfill_jobs" in table_names
    
    def test_foreign_keys_enabled(self, db):
        """Test that foreign keys are enabled."""
        result = db.fetch_one("PRAGMA foreign_keys")
        assert result[0] == 1


class TestRunOperations:
    """Test run CRUD operations."""
    
    def test_create_run(self, db):
        """Test creating a run."""
        run_id = db.create_run("TestCollector")
        
        assert run_id > 0
        
        # Verify run was created
        run = db.fetch_one("SELECT * FROM runs WHERE id = ?", (run_id,))
        assert run is not None
        assert run["script_name"] == "TestCollector"
        assert run["status"] == "running"
        assert run["started_at"] is not None
    
    def test_create_run_with_metadata(self, db):
        """Test creating a run with metadata."""
        metadata = {"source": "test", "version": "1.0"}
        run_id = db.create_run("TestCollector", metadata=metadata)
        
        run = db.fetch_one("SELECT * FROM runs WHERE id = ?", (run_id,))
        assert run["metadata"] is not None
        
        import json
        stored_metadata = json.loads(run["metadata"])
        assert stored_metadata == metadata
    
    def test_update_run_status(self, db):
        """Test updating run status."""
        run_id = db.create_run("TestCollector")
        
        db.update_run_status(run_id, "success")
        
        run = db.fetch_one("SELECT * FROM runs WHERE id = ?", (run_id,))
        assert run["status"] == "success"
        assert run["finished_at"] is not None
        assert run["duration_ms"] is not None
        assert run["duration_ms"] >= 0  # Can be 0 for very fast runs
    
    def test_update_run_status_with_checkpoint(self, db):
        """Test updating run status with checkpoint ID."""
        run_id = db.create_run("TestCollector")
        checkpoint_id = 123
        
        db.update_run_status(run_id, "checkpointed", checkpoint_id=checkpoint_id)
        
        run = db.fetch_one("SELECT * FROM runs WHERE id = ?", (run_id,))
        assert run["status"] == "checkpointed"
        assert run["checkpoint_id"] == checkpoint_id


class TestResultOperations:
    """Test result CRUD operations."""
    
    def test_insert_results(self, db):
        """Test inserting results."""
        run_id = db.create_run("TestCollector")
        
        items = [
            {"title": "Item 1", "value": 100},
            {"title": "Item 2", "value": 200},
            {"title": "Item 3", "value": 300}
        ]
        
        inserted = db.insert_results(run_id, items)
        
        assert inserted == 3
        
        # Verify results were inserted
        results = db.fetch_all("SELECT * FROM results WHERE run_id = ?", (run_id,))
        assert len(results) == 3
    
    def test_insert_results_with_deduplication(self, db):
        """Test that duplicate items are not inserted."""
        run_id = db.create_run("TestCollector")
        
        items = [
            {"title": "Item 1", "value": 100},
            {"title": "Item 2", "value": 200}
        ]
        
        # Insert first time
        inserted1 = db.insert_results(run_id, items, generate_hash=True)
        assert inserted1 == 2
        
        # Try to insert same items again
        inserted2 = db.insert_results(run_id, items, generate_hash=True)
        assert inserted2 == 0  # No new items inserted
        
        # Verify only 2 results exist
        results = db.fetch_all("SELECT * FROM results WHERE run_id = ?", (run_id,))
        assert len(results) == 2
    
    def test_insert_results_without_hash(self, db):
        """Test inserting results without hash (allows duplicates)."""
        run_id = db.create_run("TestCollector")
        
        items = [{"title": "Item 1"}]
        
        # Insert multiple times
        db.insert_results(run_id, items, generate_hash=False)
        db.insert_results(run_id, items, generate_hash=False)
        
        # Should have duplicates
        results = db.fetch_all("SELECT * FROM results WHERE run_id = ?", (run_id,))
        assert len(results) == 2


class TestErrorOperations:
    """Test error tracking operations."""
    
    def test_insert_error(self, db):
        """Test inserting an error."""
        run_id = db.create_run("TestCollector")
        
        error_id = db.insert_error(
            run_id,
            "ValueError",
            "Invalid input",
            "Traceback: ..."
        )
        
        assert error_id > 0
        
        # Verify error was inserted
        error = db.fetch_one("SELECT * FROM errors WHERE id = ?", (error_id,))
        assert error is not None
        assert error["error_type"] == "ValueError"
        assert error["error_message"] == "Invalid input"
        assert error["traceback"] == "Traceback: ..."


class TestStatistics:
    """Test statistics queries."""
    
    def test_get_run_stats(self, db):
        """Test getting run statistics."""
        # Create multiple runs
        run1 = db.create_run("TestCollector")
        db.update_run_status(run1, "success")
        
        run2 = db.create_run("TestCollector")
        db.update_run_status(run2, "success")
        
        run3 = db.create_run("TestCollector")
        db.update_run_status(run3, "failure")
        
        # Get stats
        stats = db.get_run_stats("TestCollector")
        
        assert stats["total_runs"] == 3
        assert stats["successful_runs"] == 2
        assert stats["failed_runs"] == 1
        assert stats["avg_duration_ms"] is not None
    
    def test_get_run_stats_all_collectors(self, db):
        """Test getting stats for all collectors."""
        db.create_run("Collector1")
        db.create_run("Collector2")
        
        stats = db.get_run_stats()
        
        assert stats["total_runs"] == 2


class TestTransactions:
    """Test transaction handling."""
    
    def test_transaction_commit(self, db):
        """Test transaction commit."""
        with db.transaction():
            run_id = db.execute(
                "INSERT INTO runs (script_name, started_at, status) VALUES (?, ?, ?)",
                ("TestCollector", datetime.now(timezone.utc).isoformat(), "running")
            ).lastrowid
        
        # Verify committed
        run = db.fetch_one("SELECT * FROM runs WHERE id = ?", (run_id,))
        assert run is not None
    
    def test_transaction_rollback(self, db):
        """Test transaction rollback on error."""
        try:
            with db.transaction():
                db.execute(
                    "INSERT INTO runs (script_name, started_at, status) VALUES (?, ?, ?)",
                    ("TestCollector", datetime.now(timezone.utc).isoformat(), "running")
                )
                # Force an error
                raise ValueError("Test error")
        except DatabaseError:
            pass
        
        # Verify rolled back
        runs = db.fetch_all("SELECT * FROM runs")
        assert len(runs) == 0


class TestThreadSafety:
    """Test thread safety of database operations."""
    
    def test_concurrent_inserts(self, db):
        """Test concurrent inserts from multiple threads."""
        results = []
        errors = []
        
        def insert_run(n):
            try:
                run_id = db.create_run(f"Collector{n}")
                results.append(run_id)
            except Exception as e:
                errors.append(e)
        
        # Insert from multiple threads
        threads = []
        for i in range(20):
            t = threading.Thread(target=insert_run, args=(i,))
            threads.append(t)
            t.start()
        
        for t in threads:
            t.join()
        
        # All should succeed
        assert len(errors) == 0
        assert len(results) == 20
        assert len(set(results)) == 20  # All unique IDs
    
    def test_concurrent_reads(self, db):
        """Test concurrent reads from multiple threads."""
        # Create some data
        for i in range(10):
            db.create_run(f"Collector{i}")
        
        results = []
        errors = []
        
        def read_runs():
            try:
                runs = db.fetch_all("SELECT * FROM runs")
                results.append(len(runs))
            except Exception as e:
                errors.append(e)
        
        # Read from multiple threads
        threads = []
        for i in range(20):
            t = threading.Thread(target=read_runs)
            threads.append(t)
            t.start()
        
        for t in threads:
            t.join()
        
        # All should succeed
        assert len(errors) == 0
        assert all(count == 10 for count in results)


class TestIntegrityConstraints:
    """Test database integrity constraints."""
    
    def test_foreign_key_constraint(self, db):
        """Test that foreign key constraints are enforced."""
        # Try to insert result with non-existent run_id
        with pytest.raises(IntegrityError):
            db.execute(
                "INSERT INTO results (run_id, collected_at, data) VALUES (?, ?, ?)",
                (99999, datetime.now(timezone.utc).isoformat(), "{}")
            )
            db.commit()
    
    def test_unique_constraint(self, db):
        """Test that unique constraints are enforced."""
        run_id = db.create_run("TestCollector")
        
        # Insert result with hash
        import hashlib
        data = '{"test": "data"}'
        item_hash = hashlib.sha256(data.encode()).hexdigest()
        
        db.execute(
            "INSERT INTO results (run_id, collected_at, data, item_hash) VALUES (?, ?, ?, ?)",
            (run_id, datetime.now(timezone.utc).isoformat(), data, item_hash)
        )
        db.commit()
        
        # Try to insert duplicate
        with pytest.raises(IntegrityError):
            db.execute(
                "INSERT INTO results (run_id, collected_at, data, item_hash) VALUES (?, ?, ?, ?)",
                (run_id, datetime.now(timezone.utc).isoformat(), data, item_hash)
            )
            db.commit()


if __name__ == "__main__":
    pytest.main([__file__, "-v"])

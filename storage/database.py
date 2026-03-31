"""
Database abstraction layer for SQLite storage.

Provides thread-safe access to the information-bot database with
connection pooling, transaction management, and schema initialization.
"""

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .exceptions import DatabaseError, IntegrityError


class Database:
    """
    Thread-safe SQLite database manager.
    
    Features:
    - Automatic schema initialization
    - Thread-local connections for concurrency safety
    - Transaction support with context managers
    - JSON serialization helpers
    """
    
    def __init__(self, db_path: str = "data/information_bot.db"):
        """
        Initialize database connection.
        
        Args:
            db_path: Path to SQLite database file
        """
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        
        # Thread-local storage for connections
        self._local = threading.local()
        
        # Initialize schema
        self._init_schema()
    
    def _get_connection(self) -> sqlite3.Connection:
        """Get thread-local database connection."""
        if not hasattr(self._local, "connection"):
            self._local.connection = sqlite3.connect(
                str(self.db_path),
                check_same_thread=False,
                timeout=30.0
            )
            self._local.connection.row_factory = sqlite3.Row
            # Enable foreign keys
            self._local.connection.execute("PRAGMA foreign_keys = ON")
        return self._local.connection
    
    def _init_schema(self) -> None:
        """Initialize database schema from schema.sql."""
        schema_path = Path(__file__).parent / "schema.sql"
        
        if not schema_path.exists():
            raise DatabaseError(f"Schema file not found: {schema_path}")
        
        with open(schema_path) as f:
            schema_sql = f.read()
        
        conn = self._get_connection()
        try:
            conn.executescript(schema_sql)
            conn.commit()
        except sqlite3.Error as e:
            raise DatabaseError(f"Failed to initialize schema: {e}") from e
    
    @contextmanager
    def transaction(self):
        """
        Context manager for database transactions.
        
        Usage:
            with db.transaction():
                db.execute("INSERT INTO ...")
                db.execute("UPDATE ...")
        """
        conn = self._get_connection()
        try:
            yield conn
            conn.commit()
        except Exception as e:
            conn.rollback()
            raise DatabaseError(f"Transaction failed: {e}") from e
    
    def execute(
        self,
        query: str,
        params: Optional[Tuple] = None
    ) -> sqlite3.Cursor:
        """
        Execute a SQL query.
        
        Args:
            query: SQL query string
            params: Query parameters
            
        Returns:
            Cursor object
        """
        conn = self._get_connection()
        try:
            if params:
                return conn.execute(query, params)
            return conn.execute(query)
        except sqlite3.IntegrityError as e:
            raise IntegrityError(f"Integrity constraint violated: {e}") from e
        except sqlite3.Error as e:
            raise DatabaseError(f"Query failed: {e}") from e
    
    def executemany(
        self,
        query: str,
        params_list: List[Tuple]
    ) -> sqlite3.Cursor:
        """
        Execute a SQL query with multiple parameter sets.
        
        Args:
            query: SQL query string
            params_list: List of parameter tuples
            
        Returns:
            Cursor object
        """
        conn = self._get_connection()
        try:
            return conn.executemany(query, params_list)
        except sqlite3.IntegrityError as e:
            raise IntegrityError(f"Integrity constraint violated: {e}") from e
        except sqlite3.Error as e:
            raise DatabaseError(f"Batch query failed: {e}") from e
    
    def fetch_one(
        self,
        query: str,
        params: Optional[Tuple] = None
    ) -> Optional[sqlite3.Row]:
        """Fetch a single row."""
        cursor = self.execute(query, params)
        return cursor.fetchone()
    
    def fetch_all(
        self,
        query: str,
        params: Optional[Tuple] = None
    ) -> List[sqlite3.Row]:
        """Fetch all rows."""
        cursor = self.execute(query, params)
        return cursor.fetchall()
    
    def commit(self) -> None:
        """Commit current transaction."""
        conn = self._get_connection()
        conn.commit()
    
    def rollback(self) -> None:
        """Rollback current transaction."""
        conn = self._get_connection()
        conn.rollback()
    
    def close(self) -> None:
        """Close database connection."""
        if hasattr(self._local, "connection"):
            self._local.connection.close()
            delattr(self._local, "connection")
    
    # Helper methods for common operations
    
    def create_run(
        self,
        script_name: str,
        metadata: Optional[Dict[str, Any]] = None
    ) -> int:
        """
        Create a new run record.
        
        Args:
            script_name: Name of the collector script
            metadata: Optional metadata dict
            
        Returns:
            run_id
        """
        cursor = self.execute(
            """
            INSERT INTO runs (script_name, started_at, status, metadata)
            VALUES (?, ?, 'running', ?)
            """,
            (script_name, datetime.now(timezone.utc).isoformat(),
             json.dumps(metadata) if metadata else None)
        )
        self.commit()
        return cursor.lastrowid
    
    def update_run_status(
        self,
        run_id: int,
        status: str,
        checkpoint_id: Optional[int] = None
    ) -> None:
        """Update run status and end time."""
        finished_at = datetime.now(timezone.utc).isoformat()
        
        # Calculate duration
        run = self.fetch_one("SELECT started_at FROM runs WHERE id = ?", (run_id,))
        if run:
            started = datetime.fromisoformat(run["started_at"])
            duration_ms = int((datetime.now(timezone.utc) - started).total_seconds() * 1000)
        else:
            duration_ms = None
        
        self.execute(
            """
            UPDATE runs
            SET status = ?, finished_at = ?, duration_ms = ?, checkpoint_id = ?
            WHERE id = ?
            """,
            (status, finished_at, duration_ms, checkpoint_id, run_id)
        )
        self.commit()
    
    def insert_results(
        self,
        run_id: int,
        items: List[Dict[str, Any]],
        generate_hash: bool = True
    ) -> int:
        """
        Insert collected data items.
        
        Args:
            run_id: Run ID
            items: List of data items
            generate_hash: Whether to generate hash for deduplication
            
        Returns:
            Number of items inserted
        """
        import hashlib
        
        params = []
        for item in items:
            item_json = json.dumps(item, sort_keys=True)
            item_hash = hashlib.sha256(item_json.encode()).hexdigest() if generate_hash else None
            
            params.append((
                run_id,
                datetime.now(timezone.utc).isoformat(),
                item_json,
                item_hash
            ))
        
        try:
            cursor = self.executemany(
                """
                INSERT INTO results (run_id, collected_at, data, item_hash)
                VALUES (?, ?, ?, ?)
                """,
                params
            )
            self.commit()
            return cursor.rowcount
        except IntegrityError:
            # Some items already exist, insert one by one
            inserted = 0
            for param in params:
                try:
                    self.execute(
                        """
                        INSERT INTO results (run_id, collected_at, data, item_hash)
                        VALUES (?, ?, ?, ?)
                        """,
                        param
                    )
                    inserted += 1
                except IntegrityError:
                    # Skip duplicate
                    pass
            self.commit()
            return inserted
    
    def insert_error(
        self,
        run_id: int,
        error_type: str,
        error_message: str,
        traceback: Optional[str] = None
    ) -> int:
        """Insert error record."""
        cursor = self.execute(
            """
            INSERT INTO errors (run_id, error_at, error_type, error_message, traceback)
            VALUES (?, ?, ?, ?, ?)
            """,
            (run_id, datetime.now(timezone.utc).isoformat(), error_type, error_message, traceback)
        )
        self.commit()
        return cursor.lastrowid
    
    def get_run_stats(self, script_name: Optional[str] = None) -> Dict[str, Any]:
        """
        Get statistics about runs.
        
        Args:
            script_name: Optional filter by script name
            
        Returns:
            Dictionary with statistics
        """
        where_clause = "WHERE script_name = ?" if script_name else ""
        params = (script_name,) if script_name else ()
        
        stats = self.fetch_one(
            f"""
            SELECT
                COUNT(*) as total_runs,
                SUM(CASE WHEN status = 'success' THEN 1 ELSE 0 END) as successful_runs,
                SUM(CASE WHEN status = 'failure' THEN 1 ELSE 0 END) as failed_runs,
                AVG(duration_ms) as avg_duration_ms
            FROM runs
            {where_clause}
            """,
            params
        )
        
        return dict(stats) if stats else {}

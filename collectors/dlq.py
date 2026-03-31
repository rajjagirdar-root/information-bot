"""
Dead Letter Queue (DLQ) Module

Provides dead-letter queue functionality for handling failed and invalid records.
Routes problematic items to a separate storage for inspection and retry.

Features:
- Multiple DLQ backends (file, in-memory)
- Automatic failure reason tracking
- Retry mechanisms with configurable attempts
- Inspection and recovery tools
- Metrics and reporting

Example Usage:
    ```python
    from collectors.dlq import DeadLetterQueue, FileDLQ
    
    # Create DLQ
    dlq = FileDLQ(directory="/var/log/dlq")
    
    # Send failed item to DLQ
    try:
        process_item(item)
    except Exception as e:
        dlq.send(item, reason=str(e), error_type=type(e).__name__)
    
    # Later, inspect and retry failed items
    failed_items = dlq.list_items(limit=10)
    for item_id, item_data in failed_items:
        if can_retry(item_data):
            dlq.retry(item_id)
    ```
"""

import json
import logging
import os
import threading
import time
import uuid
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field, is_dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from collectors.utils import CollectorError

logger = logging.getLogger(__name__)


class DLQError(CollectorError):
    """Raised when DLQ operations fail."""
    pass


@dataclass
class DLQItem:
    """
    Dead letter queue item with metadata.
    
    Attributes:
        id: Unique identifier for this DLQ item
        data: The failed/invalid item data
        reason: Human-readable failure reason
        error_type: Type of error that occurred
        timestamp: ISO 8601 timestamp when item was added to DLQ
        retry_count: Number of retry attempts
        max_retries: Maximum allowed retries
        source: Source collector/processor name
        metadata: Additional metadata
    """
    id: str
    data: Dict[str, Any]
    reason: str
    error_type: str
    timestamp: str
    retry_count: int = 0
    max_retries: int = 3
    source: Optional[str] = None
    metadata: Optional[Dict[str, Any]] = None
    last_retry: Optional[str] = None
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary."""
        return asdict(self)
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "DLQItem":
        """Create from dictionary."""
        return cls(**data)


class DeadLetterQueue(ABC):
    """
    Abstract base class for dead letter queue implementations.
    
    Provides interface for storing, retrieving, and managing failed items.
    """
    
    @abstractmethod
    def send(
        self,
        data: Dict[str, Any],
        reason: str,
        error_type: str = "Unknown",
        source: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        max_retries: int = 3
    ) -> str:
        """
        Send an item to the DLQ.
        
        Args:
            data: The failed item data
            reason: Human-readable failure reason
            error_type: Type of error that occurred
            source: Source collector/processor name
            metadata: Additional metadata
            max_retries: Maximum retry attempts for this item
            
        Returns:
            Unique ID of the DLQ item
        """
        pass
    
    @abstractmethod
    def get(self, item_id: str) -> Optional[DLQItem]:
        """
        Retrieve a specific item from the DLQ.
        
        Args:
            item_id: ID of the item to retrieve
            
        Returns:
            DLQItem if found, None otherwise
        """
        pass
    
    @abstractmethod
    def list_items(
        self,
        limit: Optional[int] = None,
        source: Optional[str] = None,
        error_type: Optional[str] = None
    ) -> List[DLQItem]:
        """
        List items in the DLQ.
        
        Args:
            limit: Maximum number of items to return
            source: Filter by source collector
            error_type: Filter by error type
            
        Returns:
            List of DLQItem objects
        """
        pass
    
    @abstractmethod
    def remove(self, item_id: str) -> bool:
        """
        Remove an item from the DLQ.
        
        Args:
            item_id: ID of the item to remove
            
        Returns:
            True if item was removed, False if not found
        """
        pass
    
    @abstractmethod
    def retry(self, item_id: str) -> Optional[Dict[str, Any]]:
        """
        Mark an item for retry and return its data.
        
        Increments retry count and updates last_retry timestamp.
        Removes item from DLQ if max_retries exceeded.
        
        Args:
            item_id: ID of the item to retry
            
        Returns:
            Item data if retry is allowed, None if max retries exceeded
        """
        pass
    
    @abstractmethod
    def clear(self, older_than_days: Optional[int] = None) -> int:
        """
        Clear items from the DLQ.
        
        Args:
            older_than_days: Only clear items older than this many days.
                           None = clear all items.
            
        Returns:
            Number of items cleared
        """
        pass
    
    @abstractmethod
    def size(self) -> int:
        """Return the number of items in the DLQ."""
        pass
    
    @abstractmethod
    def get_stats(self) -> Dict[str, Any]:
        """Get DLQ statistics."""
        pass


class InMemoryDLQ(DeadLetterQueue):
    """
    In-memory dead letter queue.
    
    Fast but doesn't persist across restarts. Useful for testing and
    short-lived processes.
    """
    
    def __init__(self):
        """Initialize in-memory DLQ."""
        self.items: Dict[str, DLQItem] = {}
        self._lock = threading.Lock()
    
    def send(
        self,
        data: Dict[str, Any],
        reason: str,
        error_type: str = "Unknown",
        source: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        max_retries: int = 3
    ) -> str:
        """Send item to DLQ."""
        item_id = str(uuid.uuid4())
        
        dlq_item = DLQItem(
            id=item_id,
            data=data,
            reason=reason,
            error_type=error_type,
            timestamp=datetime.now(timezone.utc).isoformat(),
            source=source,
            metadata=metadata,
            max_retries=max_retries
        )

        with self._lock:
            self.items[item_id] = dlq_item
        logger.warning(f"Item sent to DLQ: {error_type} - {reason[:100]}")
        
        return item_id
    
    def get(self, item_id: str) -> Optional[DLQItem]:
        """Get item from DLQ."""
        with self._lock:
            return self.items.get(item_id)
    
    def list_items(
        self,
        limit: Optional[int] = None,
        source: Optional[str] = None,
        error_type: Optional[str] = None
    ) -> List[DLQItem]:
        """List items in DLQ."""
        with self._lock:
            items = list(self.items.values())
        
        # Apply filters
        if source:
            items = [i for i in items if i.source == source]
        if error_type:
            items = [i for i in items if i.error_type == error_type]
        
        # Sort by timestamp (newest first)
        items.sort(key=lambda x: x.timestamp, reverse=True)
        
        # Apply limit
        if limit:
            items = items[:limit]
        
        return items
    
    def remove(self, item_id: str) -> bool:
        """Remove item from DLQ."""
        with self._lock:
            if item_id in self.items:
                del self.items[item_id]
                return True
        return False
    
    def retry(self, item_id: str) -> Optional[Dict[str, Any]]:
        """Mark item for retry."""
        with self._lock:
            item = self.items.get(item_id)
            if not item:
                return None
            
            # Check if max retries exceeded
            if item.retry_count >= item.max_retries:
                logger.warning(
                    f"DLQ item {item_id} exceeded max retries ({item.max_retries}), "
                    "removing from DLQ"
                )
                del self.items[item_id]
                return None
        
            # Increment retry count
            item.retry_count += 1
            item.last_retry = datetime.now(timezone.utc).isoformat()

        logger.info(
            f"Retrying DLQ item {item_id} (attempt {item.retry_count}/{item.max_retries})"
        )
        
        return item.data
    
    def clear(self, older_than_days: Optional[int] = None) -> int:
        """Clear items from DLQ."""
        with self._lock:
            if older_than_days is None:
                count = len(self.items)
                self.items.clear()
                return count
            
            # Filter by age
            cutoff_time = time.time() - (older_than_days * 86400)
            items_to_remove = [
                item_id for item_id, item in self.items.items()
                if datetime.fromisoformat(item.timestamp).timestamp() < cutoff_time
            ]
            
            for item_id in items_to_remove:
                del self.items[item_id]
            
            return len(items_to_remove)
    
    def size(self) -> int:
        """Get DLQ size."""
        with self._lock:
            return len(self.items)
    
    def get_stats(self) -> Dict[str, Any]:
        """Get DLQ statistics."""
        with self._lock:
            items = list(self.items.values())
        
        # Count by error type
        error_counts: Dict[str, int] = {}
        for item in items:
            error_counts[item.error_type] = error_counts.get(item.error_type, 0) + 1
        
        # Count by source
        source_counts: Dict[str, int] = {}
        for item in items:
            if item.source:
                source_counts[item.source] = source_counts.get(item.source, 0) + 1
        
        # Count items needing retry
        needs_retry = sum(1 for i in items if i.retry_count < i.max_retries)
        
        return {
            "total_items": len(items),
            "needs_retry": needs_retry,
            "error_counts": error_counts,
            "source_counts": source_counts,
            "backend": "in-memory"
        }


class FileDLQ(DeadLetterQueue):
    """
    File-based dead letter queue.
    
    Persists items to disk as JSON files. Survives restarts and provides
    easy inspection of failed items.
    
    Directory structure:
        dlq_directory/
            <item_id_1>.json
            <item_id_2>.json
            ...
    """
    
    def __init__(self, directory: Union[str, Path], auto_create: bool = True):
        """
        Initialize file-based DLQ.
        
        Args:
            directory: Directory to store DLQ item files
            auto_create: If True, creates directory if it doesn't exist
        """
        self.directory = Path(directory)
        
        if auto_create:
            self.directory.mkdir(parents=True, exist_ok=True)
        elif not self.directory.exists():
            raise DLQError(f"DLQ directory does not exist: {self.directory}")
    
    def _get_item_path(self, item_id: str) -> Path:
        """Get file path for an item."""
        return self.directory / f"{item_id}.json"
    
    def send(
        self,
        data: Dict[str, Any],
        reason: str,
        error_type: str = "Unknown",
        source: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        max_retries: int = 3
    ) -> str:
        """Send item to DLQ."""
        item_id = str(uuid.uuid4())
        
        dlq_item = DLQItem(
            id=item_id,
            data=data,
            reason=reason,
            error_type=error_type,
            timestamp=datetime.now(timezone.utc).isoformat(),
            source=source,
            metadata=metadata,
            max_retries=max_retries
        )
        
        # Write to file
        item_path = self._get_item_path(item_id)
        try:
            with open(item_path, 'w') as f:
                json.dump(dlq_item.to_dict(), f, indent=2, default=str)
            logger.warning(f"Item sent to DLQ: {error_type} - {reason[:100]}")
        except Exception as e:
            raise DLQError(f"Failed to write DLQ item to {item_path}: {e}") from e
        
        return item_id
    
    def get(self, item_id: str) -> Optional[DLQItem]:
        """Get item from DLQ."""
        item_path = self._get_item_path(item_id)
        
        if not item_path.exists():
            return None
        
        try:
            with open(item_path, 'r') as f:
                data = json.load(f)
            return DLQItem.from_dict(data)
        except Exception as e:
            logger.error(f"Failed to read DLQ item {item_id}: {e}")
            return None
    
    def list_items(
        self,
        limit: Optional[int] = None,
        source: Optional[str] = None,
        error_type: Optional[str] = None
    ) -> List[DLQItem]:
        """List items in DLQ."""
        items = []
        
        # Read all JSON files
        for item_path in self.directory.glob("*.json"):
            try:
                with open(item_path, 'r') as f:
                    data = json.load(f)
                item = DLQItem.from_dict(data)
                
                # Apply filters
                if source and item.source != source:
                    continue
                if error_type and item.error_type != error_type:
                    continue
                
                items.append(item)
            except Exception as e:
                logger.error(f"Failed to read DLQ item {item_path}: {e}")
        
        # Sort by timestamp (newest first)
        items.sort(key=lambda x: x.timestamp, reverse=True)
        
        # Apply limit
        if limit:
            items = items[:limit]
        
        return items
    
    def remove(self, item_id: str) -> bool:
        """Remove item from DLQ."""
        item_path = self._get_item_path(item_id)
        
        if item_path.exists():
            try:
                item_path.unlink()
                return True
            except Exception as e:
                raise DLQError(f"Failed to remove DLQ item {item_id}: {e}") from e
        
        return False
    
    def retry(self, item_id: str) -> Optional[Dict[str, Any]]:
        """Mark item for retry."""
        item = self.get(item_id)
        if not item:
            return None
        
        # Check if max retries exceeded
        if item.retry_count >= item.max_retries:
            logger.warning(
                f"DLQ item {item_id} exceeded max retries ({item.max_retries}), "
                "removing from DLQ"
            )
            self.remove(item_id)
            return None
        
        # Increment retry count
        item.retry_count += 1
        item.last_retry = datetime.now(timezone.utc).isoformat()
        
        # Update file
        item_path = self._get_item_path(item_id)
        try:
            with open(item_path, 'w') as f:
                json.dump(item.to_dict(), f, indent=2, default=str)
        except Exception as e:
            raise DLQError(f"Failed to update DLQ item {item_id}: {e}") from e
        
        logger.info(
            f"Retrying DLQ item {item_id} (attempt {item.retry_count}/{item.max_retries})"
        )
        
        return item.data
    
    def clear(self, older_than_days: Optional[int] = None) -> int:
        """Clear items from DLQ."""
        count = 0
        cutoff_time = None
        
        if older_than_days is not None:
            cutoff_time = time.time() - (older_than_days * 86400)
        
        for item_path in self.directory.glob("*.json"):
            should_remove = False
            
            if cutoff_time is None:
                should_remove = True
            else:
                try:
                    with open(item_path, 'r') as f:
                        data = json.load(f)
                    item_time = datetime.fromisoformat(data['timestamp']).timestamp()
                    if item_time < cutoff_time:
                        should_remove = True
                except Exception as e:
                    logger.error(f"Failed to check age of {item_path}: {e}")
            
            if should_remove:
                try:
                    item_path.unlink()
                    count += 1
                except Exception as e:
                    logger.error(f"Failed to remove {item_path}: {e}")
        
        return count
    
    def size(self) -> int:
        """Get DLQ size."""
        return len(list(self.directory.glob("*.json")))
    
    def get_stats(self) -> Dict[str, Any]:
        """Get DLQ statistics."""
        items = self.list_items()
        
        # Count by error type
        error_counts: Dict[str, int] = {}
        for item in items:
            error_counts[item.error_type] = error_counts.get(item.error_type, 0) + 1
        
        # Count by source
        source_counts: Dict[str, int] = {}
        for item in items:
            if item.source:
                source_counts[item.source] = source_counts.get(item.source, 0) + 1
        
        # Count items needing retry
        needs_retry = sum(1 for i in items if i.retry_count < i.max_retries)
        
        return {
            "total_items": len(items),
            "needs_retry": needs_retry,
            "error_counts": error_counts,
            "source_counts": source_counts,
            "backend": f"file ({self.directory})"
        }


# ---------------------------------------------------------------------------
# Shared DLQ singleton factory
# ---------------------------------------------------------------------------

_dlq_instance: Optional[DeadLetterQueue] = None
_dlq_lock = threading.Lock()


def get_dlq() -> DeadLetterQueue:
    """Return the shared DLQ singleton.

    Both ``bot/scheduler.py`` and ``api/server.py`` call this function so that
    all components operate on the same queue instance.

    If the ``DLQ_DIR`` environment variable is set, a ``FileDLQ`` backed by
    that directory is used (items survive restarts).  Otherwise an
    ``InMemoryDLQ`` is used.
    """
    global _dlq_instance
    if _dlq_instance is None:
        with _dlq_lock:
            if _dlq_instance is None:
                dlq_dir = os.environ.get("DLQ_DIR", "")
                if dlq_dir:
                    _dlq_instance = FileDLQ(directory=dlq_dir)
                    logger.info(f"Shared DLQ initialised: FileDLQ at {dlq_dir}")
                else:
                    _dlq_instance = InMemoryDLQ()
                    logger.info("Shared DLQ initialised: InMemoryDLQ")
    return _dlq_instance


def set_dlq(dlq: DeadLetterQueue) -> None:
    """Replace the shared DLQ singleton (useful for testing)."""
    global _dlq_instance
    with _dlq_lock:
        _dlq_instance = dlq

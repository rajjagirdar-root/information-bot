"""
Deduplication Module

Provides content-based deduplication for data collectors to prevent duplicate
records from being stored. Supports multiple deduplication strategies and
configurable storage backends.

Features:
- Content-based deduplication using hashes
- Multiple hash strategies (full content, selected fields, custom)
- In-memory and file-based storage backends
- Configurable TTL for hash expiration
- Batch deduplication for efficiency

Example Usage:
    ```python
    from collectors.deduplication import Deduplicator, InMemoryStore
    
    # Create deduplicator
    store = InMemoryStore(max_size=10000)
    dedup = Deduplicator(store=store, hash_fields=["title", "link"])
    
    # Filter duplicates
    items = [{"title": "A", "link": "http://a.com"}, ...]
    unique_items = dedup.filter_duplicates(items)
    
    # Or check individually
    if not dedup.is_duplicate(item):
        process_item(item)
    ```
"""

import hashlib
import json
import logging
import threading
import time
from abc import ABC, abstractmethod
from collections import OrderedDict
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Union

from collectors.utils import CollectorError

logger = logging.getLogger(__name__)


class DeduplicationError(CollectorError):
    """Raised when deduplication operations fail."""
    pass


class DeduplicationStore(ABC):
    """
    Abstract base class for deduplication storage backends.
    
    Stores content hashes to track which items have been seen before.
    Subclasses implement different storage strategies (memory, disk, database).
    """
    
    @abstractmethod
    def contains(self, content_hash: str) -> bool:
        """Check if a content hash exists in the store."""
        pass
    
    @abstractmethod
    def add(self, content_hash: str, timestamp: Optional[float] = None) -> None:
        """Add a content hash to the store."""
        pass
    
    @abstractmethod
    def remove(self, content_hash: str) -> None:
        """Remove a content hash from the store."""
        pass
    
    @abstractmethod
    def clear(self) -> None:
        """Clear all hashes from the store."""
        pass
    
    @abstractmethod
    def size(self) -> int:
        """Return the number of hashes in the store."""
        pass
    
    @abstractmethod
    def cleanup_expired(self, ttl_seconds: Optional[int] = None) -> int:
        """Remove expired hashes. Returns number of removed items."""
        pass


class InMemoryStore(DeduplicationStore):
    """
    In-memory deduplication store with LRU eviction.
    
    Stores hashes in memory with optional size limit and TTL.
    Fast but doesn't persist across restarts.
    
    Attributes:
        max_size: Maximum number of hashes to store (None = unlimited)
        hashes: OrderedDict mapping hash -> timestamp
    """
    
    def __init__(self, max_size: Optional[int] = None):
        """
        Initialize in-memory store.
        
        Args:
            max_size: Maximum number of hashes. When exceeded, oldest are evicted (LRU).
        """
        self.max_size = max_size
        self.hashes: OrderedDict[str, float] = OrderedDict()
        self._lock = threading.Lock()
    
    def contains(self, content_hash: str) -> bool:
        """Check if hash exists in store."""
        with self._lock:
            return content_hash in self.hashes
    
    def add(self, content_hash: str, timestamp: Optional[float] = None) -> None:
        """
        Add hash to store.
        
        Args:
            content_hash: Hash string to store
            timestamp: Unix timestamp (defaults to current time)
        """
        if timestamp is None:
            timestamp = time.time()

        with self._lock:
            # Move to end (most recently used)
            if content_hash in self.hashes:
                self.hashes.move_to_end(content_hash)
            else:
                self.hashes[content_hash] = timestamp
            
            # Evict oldest if over max_size
            if self.max_size and len(self.hashes) > self.max_size:
                self.hashes.popitem(last=False)  # Remove oldest (FIFO)
    
    def remove(self, content_hash: str) -> None:
        """Remove hash from store."""
        with self._lock:
            self.hashes.pop(content_hash, None)
    
    def clear(self) -> None:
        """Clear all hashes."""
        with self._lock:
            self.hashes.clear()
    
    def size(self) -> int:
        """Return number of hashes in store."""
        with self._lock:
            return len(self.hashes)
    
    def cleanup_expired(self, ttl_seconds: Optional[int] = None) -> int:
        """
        Remove hashes older than TTL.
        
        Args:
            ttl_seconds: Time-to-live in seconds. Hashes older than this are removed.
            
        Returns:
            Number of hashes removed
        """
        if ttl_seconds is None:
            return 0
        
        current_time = time.time()
        cutoff_time = current_time - ttl_seconds

        with self._lock:
            # Find expired hashes
            expired = [h for h, ts in self.hashes.items() if ts < cutoff_time]
            
            # Remove them
            for h in expired:
                del self.hashes[h]
        
        if expired:
            logger.info(f"Cleaned up {len(expired)} expired hashes (TTL={ttl_seconds}s)")
        
        return len(expired)


class FileStore(DeduplicationStore):
    """
    File-based deduplication store.
    
    Stores hashes in a JSON file for persistence across restarts.
    Slower than in-memory but survives process restarts.
    
    Attributes:
        file_path: Path to the JSON file storing hashes
        hashes: Dictionary mapping hash -> timestamp
    """
    
    def __init__(self, file_path: Union[str, Path], auto_load: bool = True):
        """
        Initialize file-based store.
        
        Args:
            file_path: Path to JSON file for storing hashes
            auto_load: If True, loads existing hashes from file on init
        """
        self.file_path = Path(file_path)
        self.hashes: Dict[str, float] = {}
        self._lock = threading.Lock()
        
        if auto_load and self.file_path.exists():
            self.load()
    
    def contains(self, content_hash: str) -> bool:
        """Check if hash exists in store."""
        with self._lock:
            return content_hash in self.hashes
    
    def add(self, content_hash: str, timestamp: Optional[float] = None) -> None:
        """Add hash to store and save to file."""
        if timestamp is None:
            timestamp = time.time()

        with self._lock:
            self.hashes[content_hash] = timestamp
            self._save_locked()
    
    def remove(self, content_hash: str) -> None:
        """Remove hash from store."""
        with self._lock:
            self.hashes.pop(content_hash, None)
    
    def clear(self) -> None:
        """Clear all hashes."""
        with self._lock:
            self.hashes.clear()
    
    def size(self) -> int:
        """Return number of hashes in store."""
        with self._lock:
            return len(self.hashes)
    
    def cleanup_expired(self, ttl_seconds: Optional[int] = None) -> int:
        """Remove hashes older than TTL."""
        if ttl_seconds is None:
            return 0
        
        current_time = time.time()
        cutoff_time = current_time - ttl_seconds

        with self._lock:
            expired = [h for h, ts in self.hashes.items() if ts < cutoff_time]
            
            for h in expired:
                del self.hashes[h]
            
            if expired:
                logger.info(f"Cleaned up {len(expired)} expired hashes (TTL={ttl_seconds}s)")
                self._save_locked()
        
        return len(expired)
    
    def _save_locked(self) -> None:
        """Save hashes to file. Must be called with self._lock held."""
        try:
            self.file_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.file_path, 'w') as f:
                json.dump(self.hashes, f, indent=2)
            logger.debug(f"Saved {len(self.hashes)} hashes to {self.file_path}")
        except Exception as e:
            raise DeduplicationError(f"Failed to save hashes to {self.file_path}: {e}") from e

    def save(self) -> None:
        """Save hashes to file."""
        with self._lock:
            self._save_locked()
    
    def load(self) -> None:
        """Load hashes from file."""
        try:
            with open(self.file_path, 'r') as f:
                data = json.load(f)
            with self._lock:
                self.hashes = data
            logger.info(f"Loaded {len(data)} hashes from {self.file_path}")
        except Exception as e:
            raise DeduplicationError(f"Failed to load hashes from {self.file_path}: {e}") from e


class Deduplicator:
    """
    Content-based deduplicator for data collectors.
    
    Filters duplicate items based on content hashes. Supports multiple
    hashing strategies and configurable storage backends.
    
    Attributes:
        store: DeduplicationStore instance for hash storage
        hash_fields: List of field names to include in hash (None = all fields)
        hash_algorithm: Hash algorithm to use ('md5', 'sha1', 'sha256')
        ttl_seconds: Time-to-live for hashes in seconds (None = never expire)
    """
    
    def __init__(
        self,
        store: Optional[DeduplicationStore] = None,
        hash_fields: Optional[List[str]] = None,
        hash_algorithm: str = "md5",
        ttl_seconds: Optional[int] = None
    ):
        """
        Initialize deduplicator.
        
        Args:
            store: Storage backend (defaults to InMemoryStore with 10k max size)
            hash_fields: Fields to include in hash. None = use all fields.
            hash_algorithm: Hash algorithm ('md5', 'sha1', 'sha256')
            ttl_seconds: Hash expiration time in seconds. None = never expire.
        """
        self.store = store or InMemoryStore(max_size=10000)
        self.hash_fields = hash_fields
        self.hash_algorithm = hash_algorithm
        self.ttl_seconds = ttl_seconds
        
        # Validate hash algorithm
        if hash_algorithm not in ('md5', 'sha1', 'sha256'):
            raise DeduplicationError(
                f"Unsupported hash algorithm: {hash_algorithm}. "
                "Use 'md5', 'sha1', or 'sha256'."
            )
    
    def compute_hash(self, item: Dict[str, Any]) -> str:
        """
        Compute content hash for an item.
        
        Args:
            item: Dictionary to hash
            
        Returns:
            Hex string of content hash
        """
        # Convert dataclass to dict if needed
        if is_dataclass(item):
            item = asdict(item)
        
        # Select fields to hash
        if self.hash_fields:
            hash_content = {k: item.get(k) for k in self.hash_fields if k in item}
        else:
            hash_content = item
        
        # Serialize to JSON (sorted keys for consistency)
        json_str = json.dumps(hash_content, sort_keys=True, default=str)
        
        # Compute hash
        hash_func = getattr(hashlib, self.hash_algorithm)
        content_hash = hash_func(json_str.encode('utf-8')).hexdigest()
        
        return content_hash
    
    def is_duplicate(self, item: Dict[str, Any]) -> bool:
        """
        Check if an item is a duplicate.
        
        Args:
            item: Dictionary to check
            
        Returns:
            True if item is a duplicate (seen before)
        """
        content_hash = self.compute_hash(item)
        return self.store.contains(content_hash)
    
    def mark_seen(self, item: Dict[str, Any]) -> str:
        """
        Mark an item as seen (add its hash to store).
        
        Args:
            item: Dictionary to mark as seen
            
        Returns:
            Content hash of the item
        """
        content_hash = self.compute_hash(item)
        self.store.add(content_hash)
        return content_hash
    
    def filter_duplicates(
        self,
        items: List[Dict[str, Any]],
        mark_as_seen: bool = True
    ) -> List[Dict[str, Any]]:
        """
        Filter out duplicate items from a list.
        
        Args:
            items: List of dictionaries to deduplicate
            mark_as_seen: If True, marks filtered items as seen in the store
            
        Returns:
            List of unique items (duplicates removed)
        """
        unique_items = []
        duplicate_count = 0
        
        for item in items:
            if not self.is_duplicate(item):
                unique_items.append(item)
                if mark_as_seen:
                    self.mark_seen(item)
            else:
                duplicate_count += 1
        
        if duplicate_count > 0:
            logger.info(
                f"Filtered {duplicate_count} duplicates, "
                f"{len(unique_items)} unique items remaining"
            )
        
        return unique_items
    
    def cleanup_expired(self) -> int:
        """
        Remove expired hashes from store.
        
        Returns:
            Number of hashes removed
        """
        if self.ttl_seconds is None:
            return 0
        
        return self.store.cleanup_expired(self.ttl_seconds)
    
    def get_stats(self) -> Dict[str, Any]:
        """
        Get deduplication statistics.
        
        Returns:
            Dictionary with statistics
        """
        return {
            "store_size": self.store.size(),
            "hash_algorithm": self.hash_algorithm,
            "hash_fields": self.hash_fields,
            "ttl_seconds": self.ttl_seconds,
            "store_type": self.store.__class__.__name__
        }

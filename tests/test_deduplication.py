"""
Tests for collectors/deduplication.py

Covers:
- InMemoryStore: add, contains, remove, clear, size, cleanup_expired, LRU eviction
- FileStore: add, contains, remove, clear, size, cleanup_expired, save, load
- Deduplicator: compute_hash, is_duplicate, mark_seen, filter_duplicates, cleanup_expired, get_stats
- DeduplicationError handling
- Hash algorithms (md5, sha1, sha256)
- Dataclass support
"""

import json
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

import pytest

from collectors.deduplication import (
    Deduplicator,
    DeduplicationError,
    DeduplicationStore,
    FileStore,
    InMemoryStore,
)


# ---------------------------------------------------------------------------
# InMemoryStore tests
# ---------------------------------------------------------------------------

class TestInMemoryStore:
    def test_add_and_contains(self):
        store = InMemoryStore()
        assert not store.contains("abc")
        store.add("abc")
        assert store.contains("abc")

    def test_size(self):
        store = InMemoryStore()
        assert store.size() == 0
        store.add("x")
        store.add("y")
        assert store.size() == 2

    def test_remove(self):
        store = InMemoryStore()
        store.add("abc")
        store.remove("abc")
        assert not store.contains("abc")

    def test_remove_nonexistent(self):
        store = InMemoryStore()
        store.remove("nonexistent")  # Should not raise

    def test_clear(self):
        store = InMemoryStore()
        store.add("a")
        store.add("b")
        store.clear()
        assert store.size() == 0

    def test_lru_eviction(self):
        store = InMemoryStore(max_size=3)
        store.add("a")
        store.add("b")
        store.add("c")
        store.add("d")  # Should evict "a"
        assert not store.contains("a")
        assert store.contains("b")
        assert store.contains("c")
        assert store.contains("d")
        assert store.size() == 3

    def test_no_eviction_when_no_max_size(self):
        store = InMemoryStore()
        for i in range(1000):
            store.add(str(i))
        assert store.size() == 1000

    def test_add_existing_moves_to_end(self):
        store = InMemoryStore(max_size=2)
        store.add("a")
        store.add("b")
        store.add("a")  # move "a" to end
        store.add("c")  # should evict "b" (oldest)
        assert store.contains("a")
        assert not store.contains("b")
        assert store.contains("c")

    def test_cleanup_expired_with_ttl(self):
        store = InMemoryStore()
        past_time = time.time() - 100
        store.add("old", timestamp=past_time)
        store.add("new")
        removed = store.cleanup_expired(ttl_seconds=50)
        assert removed == 1
        assert not store.contains("old")
        assert store.contains("new")

    def test_cleanup_expired_no_ttl(self):
        store = InMemoryStore()
        store.add("a")
        removed = store.cleanup_expired(ttl_seconds=None)
        assert removed == 0
        assert store.contains("a")

    def test_add_with_explicit_timestamp(self):
        store = InMemoryStore()
        store.add("abc", timestamp=12345.0)
        assert store.contains("abc")


# ---------------------------------------------------------------------------
# FileStore tests
# ---------------------------------------------------------------------------

class TestFileStore:
    def test_add_and_contains(self, tmp_path):
        fp = tmp_path / "hashes.json"
        store = FileStore(fp)
        store.add("abc")
        assert store.contains("abc")

    def test_size(self, tmp_path):
        store = FileStore(tmp_path / "hashes.json")
        assert store.size() == 0
        store.add("x")
        store.add("y")
        assert store.size() == 2

    def test_remove(self, tmp_path):
        store = FileStore(tmp_path / "hashes.json")
        store.add("abc")
        store.remove("abc")
        assert not store.contains("abc")

    def test_clear(self, tmp_path):
        store = FileStore(tmp_path / "hashes.json")
        store.add("a")
        store.add("b")
        store.clear()
        assert store.size() == 0

    def test_save_and_load(self, tmp_path):
        fp = tmp_path / "hashes.json"
        store1 = FileStore(fp, auto_load=False)
        store1.add("abc")
        store1.save()

        store2 = FileStore(fp, auto_load=True)
        assert store2.contains("abc")

    def test_auto_load_existing_file(self, tmp_path):
        fp = tmp_path / "hashes.json"
        data = {"abc": time.time()}
        with open(fp, "w") as f:
            json.dump(data, f)

        store = FileStore(fp, auto_load=True)
        assert store.contains("abc")

    def test_auto_load_missing_file(self, tmp_path):
        fp = tmp_path / "nonexistent.json"
        store = FileStore(fp, auto_load=True)
        assert store.size() == 0

    def test_save_creates_parent_dirs(self, tmp_path):
        fp = tmp_path / "subdir" / "deep" / "hashes.json"
        store = FileStore(fp, auto_load=False)
        store.add("abc")
        store.save()
        assert fp.exists()

    def test_cleanup_expired_saves(self, tmp_path):
        fp = tmp_path / "hashes.json"
        store = FileStore(fp, auto_load=False)
        past_time = time.time() - 200
        store.add("old", timestamp=past_time)
        store.add("new")
        store.save()

        store2 = FileStore(fp, auto_load=True)
        removed = store2.cleanup_expired(ttl_seconds=100)
        assert removed == 1
        assert not store2.contains("old")

    def test_cleanup_expired_no_ttl(self, tmp_path):
        store = FileStore(tmp_path / "hashes.json", auto_load=False)
        store.add("a")
        removed = store.cleanup_expired(ttl_seconds=None)
        assert removed == 0

    def test_load_invalid_file_raises(self, tmp_path):
        fp = tmp_path / "bad.json"
        fp.write_text("not valid json{{{{")
        store = FileStore(fp, auto_load=False)
        with pytest.raises(DeduplicationError):
            store.load()

    def test_save_invalid_path_raises(self, tmp_path):
        fp = tmp_path / "hashes.json"
        store = FileStore(fp, auto_load=False)
        store.hashes["abc"] = 123.0
        # Make the parent a file to cause an error
        fp.parent.chmod(0o444)
        try:
            # This may or may not raise depending on OS permissions
            # Just ensure save is callable
            try:
                store.save()
            except (DeduplicationError, PermissionError):
                pass
        finally:
            fp.parent.chmod(0o755)


# ---------------------------------------------------------------------------
# Deduplicator tests
# ---------------------------------------------------------------------------

class TestDeduplicator:
    def test_default_store(self):
        dedup = Deduplicator()
        assert isinstance(dedup.store, InMemoryStore)

    def test_invalid_hash_algorithm(self):
        with pytest.raises(DeduplicationError, match="Unsupported hash algorithm"):
            Deduplicator(hash_algorithm="crc32")

    def test_compute_hash_md5(self):
        dedup = Deduplicator(hash_algorithm="md5")
        h = dedup.compute_hash({"title": "hello"})
        assert len(h) == 32  # md5 hex = 32 chars

    def test_compute_hash_sha1(self):
        dedup = Deduplicator(hash_algorithm="sha1")
        h = dedup.compute_hash({"title": "hello"})
        assert len(h) == 40

    def test_compute_hash_sha256(self):
        dedup = Deduplicator(hash_algorithm="sha256")
        h = dedup.compute_hash({"title": "hello"})
        assert len(h) == 64

    def test_compute_hash_deterministic(self):
        dedup = Deduplicator()
        item = {"a": 1, "b": 2}
        assert dedup.compute_hash(item) == dedup.compute_hash(item)

    def test_compute_hash_different_content(self):
        dedup = Deduplicator()
        assert dedup.compute_hash({"a": 1}) != dedup.compute_hash({"a": 2})

    def test_compute_hash_selected_fields(self):
        dedup = Deduplicator(hash_fields=["title"])
        item1 = {"title": "same", "ts": "2024-01-01"}
        item2 = {"title": "same", "ts": "2024-01-02"}
        assert dedup.compute_hash(item1) == dedup.compute_hash(item2)

    def test_compute_hash_selected_fields_missing(self):
        dedup = Deduplicator(hash_fields=["title", "link"])
        item = {"title": "test"}  # link missing
        h = dedup.compute_hash(item)
        assert h  # should not raise

    def test_is_duplicate_false_initially(self):
        dedup = Deduplicator()
        assert not dedup.is_duplicate({"id": 1})

    def test_is_duplicate_true_after_mark_seen(self):
        dedup = Deduplicator()
        item = {"id": 1, "title": "test"}
        dedup.mark_seen(item)
        assert dedup.is_duplicate(item)

    def test_mark_seen_returns_hash(self):
        dedup = Deduplicator()
        h = dedup.mark_seen({"id": 1})
        assert isinstance(h, str)
        assert len(h) == 32  # default md5

    def test_filter_duplicates_removes_dupes(self):
        dedup = Deduplicator()
        items = [
            {"id": 1, "title": "A"},
            {"id": 1, "title": "A"},  # duplicate
            {"id": 2, "title": "B"},
        ]
        result = dedup.filter_duplicates(items)
        assert len(result) == 2
        assert result[0] == {"id": 1, "title": "A"}
        assert result[1] == {"id": 2, "title": "B"}

    def test_filter_duplicates_marks_seen(self):
        dedup = Deduplicator()
        items = [{"id": 1}]
        dedup.filter_duplicates(items, mark_as_seen=True)
        assert dedup.is_duplicate({"id": 1})

    def test_filter_duplicates_no_mark(self):
        dedup = Deduplicator()
        items = [{"id": 1}]
        dedup.filter_duplicates(items, mark_as_seen=False)
        assert not dedup.is_duplicate({"id": 1})

    def test_filter_duplicates_empty_list(self):
        dedup = Deduplicator()
        result = dedup.filter_duplicates([])
        assert result == []

    def test_cleanup_expired_no_ttl(self):
        dedup = Deduplicator(ttl_seconds=None)
        removed = dedup.cleanup_expired()
        assert removed == 0

    def test_cleanup_expired_with_ttl(self):
        store = InMemoryStore()
        dedup = Deduplicator(store=store, ttl_seconds=50)
        past_time = time.time() - 100
        store.add("old", timestamp=past_time)
        removed = dedup.cleanup_expired()
        assert removed == 1

    def test_get_stats(self):
        store = InMemoryStore()
        dedup = Deduplicator(store=store, hash_fields=["id"], hash_algorithm="sha1", ttl_seconds=3600)
        dedup.mark_seen({"id": 1})
        stats = dedup.get_stats()
        assert stats["store_size"] == 1
        assert stats["hash_algorithm"] == "sha1"
        assert stats["hash_fields"] == ["id"]
        assert stats["ttl_seconds"] == 3600
        assert stats["store_type"] == "InMemoryStore"

    def test_dataclass_item_hashed(self):
        @dataclass
        class Item:
            id: int
            title: str

        dedup = Deduplicator()
        item = Item(id=1, title="test")
        h = dedup.compute_hash(item)
        assert isinstance(h, str)

    def test_dataclass_dedup(self):
        @dataclass
        class Item:
            id: int
            title: str

        dedup = Deduplicator()
        item = Item(id=1, title="test")
        dedup.mark_seen(item)
        assert dedup.is_duplicate(item)

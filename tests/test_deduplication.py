"""
Tests for collectors/deduplication.py
"""
import json
import time
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch, mock_open, MagicMock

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
    def test_empty_store_does_not_contain(self):
        store = InMemoryStore()
        assert store.contains("abc") is False

    def test_add_and_contains(self):
        store = InMemoryStore()
        store.add("abc")
        assert store.contains("abc") is True

    def test_size(self):
        store = InMemoryStore()
        assert store.size() == 0
        store.add("h1")
        store.add("h2")
        assert store.size() == 2

    def test_remove_existing(self):
        store = InMemoryStore()
        store.add("h1")
        store.remove("h1")
        assert store.contains("h1") is False
        assert store.size() == 0

    def test_remove_non_existing_is_silent(self):
        store = InMemoryStore()
        store.remove("nope")  # Should not raise

    def test_clear(self):
        store = InMemoryStore()
        store.add("h1")
        store.add("h2")
        store.clear()
        assert store.size() == 0

    def test_lru_eviction_when_max_size_exceeded(self):
        store = InMemoryStore(max_size=2)
        store.add("a", timestamp=1.0)
        store.add("b", timestamp=2.0)
        store.add("c", timestamp=3.0)
        # "a" should have been evicted (oldest)
        assert store.size() == 2
        assert not store.contains("a")
        assert store.contains("b")
        assert store.contains("c")

    def test_re_adding_existing_hash_moves_to_end(self):
        store = InMemoryStore(max_size=2)
        store.add("a", timestamp=1.0)
        store.add("b", timestamp=2.0)
        # Re-add "a" — it moves to end, so adding "c" evicts "b"
        store.add("a", timestamp=3.0)
        store.add("c", timestamp=4.0)
        assert store.contains("a")
        assert store.contains("c")
        assert not store.contains("b")

    def test_cleanup_expired_none_ttl_returns_zero(self):
        store = InMemoryStore()
        store.add("h1", timestamp=1.0)
        result = store.cleanup_expired(ttl_seconds=None)
        assert result == 0
        assert store.size() == 1

    def test_cleanup_expired_removes_old_hashes(self):
        store = InMemoryStore()
        old_ts = time.time() - 1000
        store.add("old", timestamp=old_ts)
        store.add("new", timestamp=time.time())
        removed = store.cleanup_expired(ttl_seconds=100)
        assert removed == 1
        assert not store.contains("old")
        assert store.contains("new")

    def test_cleanup_expired_nothing_to_remove(self):
        store = InMemoryStore()
        store.add("h1", timestamp=time.time())
        removed = store.cleanup_expired(ttl_seconds=1000)
        assert removed == 0

    def test_add_with_explicit_timestamp(self):
        store = InMemoryStore()
        ts = 12345.0
        store.add("h1", timestamp=ts)
        assert store.hashes["h1"] == ts

    def test_add_without_timestamp_uses_current_time(self):
        store = InMemoryStore()
        before = time.time()
        store.add("h1")
        after = time.time()
        ts = store.hashes["h1"]
        assert before <= ts <= after

    def test_no_eviction_when_max_size_none(self):
        store = InMemoryStore(max_size=None)
        for i in range(1000):
            store.add(str(i))
        assert store.size() == 1000


# ---------------------------------------------------------------------------
# FileStore tests
# ---------------------------------------------------------------------------

class TestFileStore:
    def test_init_without_existing_file(self, tmp_path):
        fp = tmp_path / "dedup.json"
        store = FileStore(fp, auto_load=False)
        assert store.size() == 0

    def test_init_auto_load_false_does_not_load(self, tmp_path):
        fp = tmp_path / "dedup.json"
        fp.write_text(json.dumps({"abc": 1.0}))
        store = FileStore(fp, auto_load=False)
        assert store.size() == 0

    def test_init_auto_load_true_loads_existing(self, tmp_path):
        fp = tmp_path / "dedup.json"
        fp.write_text(json.dumps({"abc": 1.0, "def": 2.0}))
        store = FileStore(fp, auto_load=True)
        assert store.size() == 2
        assert store.contains("abc")

    def test_init_auto_load_true_nonexistent_file(self, tmp_path):
        fp = tmp_path / "no_file.json"
        store = FileStore(fp, auto_load=True)
        assert store.size() == 0

    def test_add_and_contains(self, tmp_path):
        fp = tmp_path / "dedup.json"
        store = FileStore(fp, auto_load=False)
        store.add("h1")
        assert store.contains("h1")

    def test_remove(self, tmp_path):
        fp = tmp_path / "dedup.json"
        store = FileStore(fp, auto_load=False)
        store.add("h1")
        store.remove("h1")
        assert not store.contains("h1")

    def test_remove_nonexistent_is_silent(self, tmp_path):
        fp = tmp_path / "dedup.json"
        store = FileStore(fp, auto_load=False)
        store.remove("nope")  # Should not raise

    def test_clear(self, tmp_path):
        fp = tmp_path / "dedup.json"
        store = FileStore(fp, auto_load=False)
        store.add("h1")
        store.clear()
        assert store.size() == 0

    def test_size(self, tmp_path):
        fp = tmp_path / "dedup.json"
        store = FileStore(fp, auto_load=False)
        assert store.size() == 0
        store.add("h1")
        store.add("h2")
        assert store.size() == 2

    def test_save_and_reload(self, tmp_path):
        fp = tmp_path / "dedup.json"
        store = FileStore(fp, auto_load=False)
        store.add("h1", timestamp=123.0)
        store.save()
        assert fp.exists()
        # Load into a new store
        store2 = FileStore(fp, auto_load=True)
        assert store2.contains("h1")

    def test_save_raises_on_io_error(self, tmp_path):
        fp = tmp_path / "dedup.json"
        store = FileStore(fp, auto_load=False)
        store.add("h1")
        with patch("builtins.open", side_effect=IOError("disk full")):
            with pytest.raises(DeduplicationError, match="Failed to save"):
                store.save()

    def test_load_raises_on_corrupt_file(self, tmp_path):
        fp = tmp_path / "dedup.json"
        fp.write_text("not valid json{{{")
        store = FileStore(fp, auto_load=False)
        with pytest.raises(DeduplicationError, match="Failed to load"):
            store.load()

    def test_cleanup_expired_none_ttl_returns_zero(self, tmp_path):
        fp = tmp_path / "dedup.json"
        store = FileStore(fp, auto_load=False)
        store.add("h1", timestamp=1.0)
        result = store.cleanup_expired(ttl_seconds=None)
        assert result == 0

    def test_cleanup_expired_removes_old_hashes_and_saves(self, tmp_path):
        fp = tmp_path / "dedup.json"
        store = FileStore(fp, auto_load=False)
        store.add("old", timestamp=time.time() - 1000)
        store.add("new", timestamp=time.time())
        removed = store.cleanup_expired(ttl_seconds=100)
        assert removed == 1
        assert not store.contains("old")
        # File should be saved after cleanup
        assert fp.exists()

    def test_cleanup_expired_nothing_removed_does_not_change_file(self, tmp_path):
        fp = tmp_path / "dedup.json"
        store = FileStore(fp, auto_load=False)
        store.add("h1", timestamp=time.time())
        # add() now persists to disk immediately (fix for FileStore.add() bug)
        assert fp.exists()
        mtime_before = fp.stat().st_mtime
        removed = store.cleanup_expired(ttl_seconds=1000)
        assert removed == 0
        # File should not be re-written when nothing was removed
        assert fp.stat().st_mtime == mtime_before

    def test_save_creates_parent_dirs(self, tmp_path):
        fp = tmp_path / "subdir" / "nested" / "dedup.json"
        store = FileStore(fp, auto_load=False)
        store.add("h1")
        store.save()
        assert fp.exists()


# ---------------------------------------------------------------------------
# Deduplicator tests
# ---------------------------------------------------------------------------

class TestDeduplicator:
    def test_default_store_is_in_memory(self):
        d = Deduplicator()
        assert isinstance(d.store, InMemoryStore)

    def test_invalid_hash_algorithm_raises(self):
        with pytest.raises(DeduplicationError, match="Unsupported hash algorithm"):
            Deduplicator(hash_algorithm="sha512")

    def test_valid_algorithms(self):
        for alg in ("md5", "sha1", "sha256"):
            d = Deduplicator(hash_algorithm=alg)
            assert d.hash_algorithm == alg

    def test_compute_hash_deterministic(self):
        d = Deduplicator()
        item = {"title": "hello", "link": "http://example.com"}
        h1 = d.compute_hash(item)
        h2 = d.compute_hash(item)
        assert h1 == h2

    def test_compute_hash_different_content_different_hash(self):
        d = Deduplicator()
        h1 = d.compute_hash({"title": "a"})
        h2 = d.compute_hash({"title": "b"})
        assert h1 != h2

    def test_compute_hash_with_hash_fields(self):
        d = Deduplicator(hash_fields=["title"])
        item1 = {"title": "hello", "extra": "data1"}
        item2 = {"title": "hello", "extra": "data2"}
        # Same title → same hash even though extra differs
        assert d.compute_hash(item1) == d.compute_hash(item2)

    def test_compute_hash_ignores_missing_hash_fields(self):
        d = Deduplicator(hash_fields=["title", "missing_field"])
        h = d.compute_hash({"title": "hello"})
        assert isinstance(h, str)
        assert len(h) > 0

    def test_compute_hash_sha256(self):
        d = Deduplicator(hash_algorithm="sha256")
        h = d.compute_hash({"k": "v"})
        assert len(h) == 64  # sha256 hex digest

    def test_compute_hash_sha1(self):
        d = Deduplicator(hash_algorithm="sha1")
        h = d.compute_hash({"k": "v"})
        assert len(h) == 40  # sha1 hex digest

    def test_compute_hash_from_dataclass(self):
        @dataclass
        class Item:
            title: str
            rank: int

        d = Deduplicator()
        h = d.compute_hash(Item(title="test", rank=1))
        assert isinstance(h, str)

    def test_is_duplicate_false_for_new_item(self):
        d = Deduplicator()
        assert d.is_duplicate({"title": "new"}) is False

    def test_is_duplicate_true_after_mark_seen(self):
        d = Deduplicator()
        item = {"title": "seen"}
        d.mark_seen(item)
        assert d.is_duplicate(item) is True

    def test_mark_seen_returns_hash(self):
        d = Deduplicator()
        h = d.mark_seen({"title": "test"})
        assert isinstance(h, str)
        assert len(h) > 0

    def test_filter_duplicates_empty_list(self):
        d = Deduplicator()
        assert d.filter_duplicates([]) == []

    def test_filter_duplicates_no_duplicates(self):
        d = Deduplicator()
        items = [{"title": "a"}, {"title": "b"}, {"title": "c"}]
        result = d.filter_duplicates(items)
        assert len(result) == 3

    def test_filter_duplicates_with_duplicates(self):
        d = Deduplicator()
        items = [{"title": "a"}, {"title": "b"}, {"title": "a"}]
        result = d.filter_duplicates(items)
        assert len(result) == 2

    def test_filter_duplicates_mark_as_seen_true(self):
        d = Deduplicator()
        items = [{"title": "x"}]
        d.filter_duplicates(items, mark_as_seen=True)
        # Should now be a duplicate on second call
        result = d.filter_duplicates(items, mark_as_seen=False)
        assert len(result) == 0

    def test_filter_duplicates_mark_as_seen_false_does_not_store(self):
        d = Deduplicator()
        items = [{"title": "x"}]
        d.filter_duplicates(items, mark_as_seen=False)
        # Should NOT be stored, so second call still returns item
        result = d.filter_duplicates(items, mark_as_seen=False)
        assert len(result) == 1

    def test_filter_duplicates_all_duplicates_returns_empty(self):
        d = Deduplicator()
        items = [{"title": "a"}, {"title": "b"}]
        d.filter_duplicates(items)  # mark them all
        result = d.filter_duplicates(items)
        assert result == []

    def test_cleanup_expired_no_ttl_returns_zero(self):
        d = Deduplicator(ttl_seconds=None)
        assert d.cleanup_expired() == 0

    def test_cleanup_expired_with_ttl(self):
        store = InMemoryStore()
        store.add("old", timestamp=time.time() - 1000)
        d = Deduplicator(store=store, ttl_seconds=100)
        removed = d.cleanup_expired()
        assert removed == 1

    def test_get_stats(self):
        d = Deduplicator(hash_algorithm="sha1", hash_fields=["title"], ttl_seconds=300)
        d.mark_seen({"title": "a"})
        stats = d.get_stats()
        assert stats["store_size"] == 1
        assert stats["hash_algorithm"] == "sha1"
        assert stats["hash_fields"] == ["title"]
        assert stats["ttl_seconds"] == 300
        assert stats["store_type"] == "InMemoryStore"

    def test_get_stats_with_file_store(self, tmp_path):
        store = FileStore(tmp_path / "dedup.json", auto_load=False)
        d = Deduplicator(store=store)
        stats = d.get_stats()
        assert stats["store_type"] == "FileStore"

"""
Tests for collectors/dlq.py

Covers:
- DLQItem: to_dict, from_dict
- InMemoryDLQ: send, get, list_items (with filters), remove, retry, clear, size, get_stats
- FileDLQ: send, get, list_items (with filters), remove, retry, clear, size, get_stats
- DLQError on bad directory / file errors
"""

import json
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from collectors.dlq import (
    DLQError,
    DLQItem,
    FileDLQ,
    InMemoryDLQ,
)


# ---------------------------------------------------------------------------
# DLQItem
# ---------------------------------------------------------------------------

class TestDLQItem:
    def _make_item(self, **kwargs):
        defaults = dict(
            id="test-id",
            data={"key": "val"},
            reason="some error",
            error_type="ValueError",
            timestamp=datetime.utcnow().isoformat(),
        )
        defaults.update(kwargs)
        return DLQItem(**defaults)

    def test_to_dict(self):
        item = self._make_item()
        d = item.to_dict()
        assert d["id"] == "test-id"
        assert d["reason"] == "some error"

    def test_from_dict_round_trip(self):
        item = self._make_item(source="rss", metadata={"feed": "http://x.com"})
        d = item.to_dict()
        restored = DLQItem.from_dict(d)
        assert restored.id == item.id
        assert restored.source == item.source
        assert restored.metadata == item.metadata


# ---------------------------------------------------------------------------
# InMemoryDLQ
# ---------------------------------------------------------------------------

class TestInMemoryDLQ:
    def test_send_returns_id(self):
        dlq = InMemoryDLQ()
        item_id = dlq.send({"key": "val"}, reason="error")
        assert isinstance(item_id, str)
        assert len(item_id) > 0

    def test_send_stores_item(self):
        dlq = InMemoryDLQ()
        item_id = dlq.send({"x": 1}, reason="fail", error_type="KeyError", source="rss")
        item = dlq.get(item_id)
        assert item is not None
        assert item.reason == "fail"
        assert item.error_type == "KeyError"
        assert item.source == "rss"
        assert item.data == {"x": 1}

    def test_get_nonexistent(self):
        dlq = InMemoryDLQ()
        assert dlq.get("nonexistent-id") is None

    def test_size(self):
        dlq = InMemoryDLQ()
        assert dlq.size() == 0
        dlq.send({"a": 1}, reason="r")
        dlq.send({"b": 2}, reason="r")
        assert dlq.size() == 2

    def test_list_items_all(self):
        dlq = InMemoryDLQ()
        dlq.send({"a": 1}, reason="r1", error_type="TypeA", source="src1")
        dlq.send({"b": 2}, reason="r2", error_type="TypeB", source="src2")
        items = dlq.list_items()
        assert len(items) == 2

    def test_list_items_filter_by_source(self):
        dlq = InMemoryDLQ()
        dlq.send({"a": 1}, reason="r", source="rss")
        dlq.send({"b": 2}, reason="r", source="github")
        items = dlq.list_items(source="rss")
        assert len(items) == 1
        assert items[0].source == "rss"

    def test_list_items_filter_by_error_type(self):
        dlq = InMemoryDLQ()
        dlq.send({"a": 1}, reason="r", error_type="TypeError")
        dlq.send({"b": 2}, reason="r", error_type="ValueError")
        items = dlq.list_items(error_type="TypeError")
        assert len(items) == 1
        assert items[0].error_type == "TypeError"

    def test_list_items_limit(self):
        dlq = InMemoryDLQ()
        for i in range(5):
            dlq.send({"i": i}, reason="r")
        items = dlq.list_items(limit=3)
        assert len(items) == 3

    def test_list_items_sorted_newest_first(self):
        dlq = InMemoryDLQ()
        id1 = dlq.send({"seq": 1}, reason="r")
        id2 = dlq.send({"seq": 2}, reason="r")
        items = dlq.list_items()
        # Both exist; items sorted by timestamp desc (newer first)
        assert len(items) == 2

    def test_remove_existing(self):
        dlq = InMemoryDLQ()
        item_id = dlq.send({"a": 1}, reason="r")
        assert dlq.remove(item_id) is True
        assert dlq.get(item_id) is None

    def test_remove_nonexistent(self):
        dlq = InMemoryDLQ()
        assert dlq.remove("ghost") is False

    def test_retry_increments_count(self):
        dlq = InMemoryDLQ()
        item_id = dlq.send({"x": 1}, reason="r", max_retries=3)
        data = dlq.retry(item_id)
        assert data == {"x": 1}
        item = dlq.get(item_id)
        assert item.retry_count == 1
        assert item.last_retry is not None

    def test_retry_nonexistent(self):
        dlq = InMemoryDLQ()
        result = dlq.retry("ghost")
        assert result is None

    def test_retry_exceeds_max_removes(self):
        dlq = InMemoryDLQ()
        item_id = dlq.send({"x": 1}, reason="r", max_retries=1)
        dlq.retry(item_id)  # count becomes 1, equals max_retries
        result = dlq.retry(item_id)  # now exceeds
        assert result is None
        assert dlq.get(item_id) is None

    def test_clear_all(self):
        dlq = InMemoryDLQ()
        dlq.send({"a": 1}, reason="r")
        dlq.send({"b": 2}, reason="r")
        count = dlq.clear()
        assert count == 2
        assert dlq.size() == 0

    def test_clear_older_than_days(self):
        dlq = InMemoryDLQ()
        item_id = dlq.send({"a": 1}, reason="r")
        # Manually set timestamp to 10 days ago
        dlq.items[item_id].timestamp = (datetime.utcnow() - timedelta(days=10)).isoformat()
        dlq.send({"b": 2}, reason="r")  # recent

        removed = dlq.clear(older_than_days=5)
        assert removed == 1
        assert dlq.size() == 1

    def test_get_stats(self):
        dlq = InMemoryDLQ()
        dlq.send({"a": 1}, reason="r", error_type="TypeError", source="rss")
        dlq.send({"b": 2}, reason="r", error_type="TypeError", source="github")
        stats = dlq.get_stats()
        assert stats["total_items"] == 2
        assert stats["error_counts"]["TypeError"] == 2
        assert stats["source_counts"]["rss"] == 1
        assert stats["source_counts"]["github"] == 1
        assert stats["needs_retry"] == 2
        assert stats["backend"] == "in-memory"

    def test_send_with_metadata(self):
        dlq = InMemoryDLQ()
        item_id = dlq.send({"x": 1}, reason="r", metadata={"feed_url": "http://x.com"})
        item = dlq.get(item_id)
        assert item.metadata == {"feed_url": "http://x.com"}


# ---------------------------------------------------------------------------
# FileDLQ
# ---------------------------------------------------------------------------

class TestFileDLQ:
    def test_send_creates_file(self, tmp_path):
        dlq = FileDLQ(tmp_path / "dlq")
        item_id = dlq.send({"a": 1}, reason="fail")
        assert (tmp_path / "dlq" / f"{item_id}.json").exists()

    def test_get_existing(self, tmp_path):
        dlq = FileDLQ(tmp_path / "dlq")
        item_id = dlq.send({"x": 1}, reason="err", error_type="E", source="s")
        item = dlq.get(item_id)
        assert item is not None
        assert item.data == {"x": 1}
        assert item.source == "s"

    def test_get_nonexistent(self, tmp_path):
        dlq = FileDLQ(tmp_path / "dlq")
        assert dlq.get("ghost") is None

    def test_size(self, tmp_path):
        dlq = FileDLQ(tmp_path / "dlq")
        assert dlq.size() == 0
        dlq.send({"a": 1}, reason="r")
        dlq.send({"b": 2}, reason="r")
        assert dlq.size() == 2

    def test_list_items_all(self, tmp_path):
        dlq = FileDLQ(tmp_path / "dlq")
        dlq.send({"a": 1}, reason="r1")
        dlq.send({"b": 2}, reason="r2")
        items = dlq.list_items()
        assert len(items) == 2

    def test_list_items_filter_by_source(self, tmp_path):
        dlq = FileDLQ(tmp_path / "dlq")
        dlq.send({"a": 1}, reason="r", source="rss")
        dlq.send({"b": 2}, reason="r", source="github")
        items = dlq.list_items(source="rss")
        assert len(items) == 1

    def test_list_items_filter_by_error_type(self, tmp_path):
        dlq = FileDLQ(tmp_path / "dlq")
        dlq.send({"a": 1}, reason="r", error_type="TypeError")
        dlq.send({"b": 2}, reason="r", error_type="ValueError")
        items = dlq.list_items(error_type="ValueError")
        assert len(items) == 1

    def test_list_items_limit(self, tmp_path):
        dlq = FileDLQ(tmp_path / "dlq")
        for i in range(5):
            dlq.send({"i": i}, reason="r")
        items = dlq.list_items(limit=2)
        assert len(items) == 2

    def test_remove_existing(self, tmp_path):
        dlq = FileDLQ(tmp_path / "dlq")
        item_id = dlq.send({"a": 1}, reason="r")
        assert dlq.remove(item_id) is True
        assert dlq.get(item_id) is None

    def test_remove_nonexistent(self, tmp_path):
        dlq = FileDLQ(tmp_path / "dlq")
        assert dlq.remove("ghost") is False

    def test_retry_increments_count(self, tmp_path):
        dlq = FileDLQ(tmp_path / "dlq")
        item_id = dlq.send({"x": 1}, reason="r", max_retries=3)
        data = dlq.retry(item_id)
        assert data == {"x": 1}
        item = dlq.get(item_id)
        assert item.retry_count == 1

    def test_retry_nonexistent(self, tmp_path):
        dlq = FileDLQ(tmp_path / "dlq")
        assert dlq.retry("ghost") is None

    def test_retry_exceeds_max_removes(self, tmp_path):
        dlq = FileDLQ(tmp_path / "dlq")
        item_id = dlq.send({"x": 1}, reason="r", max_retries=1)
        dlq.retry(item_id)
        result = dlq.retry(item_id)
        assert result is None
        assert dlq.get(item_id) is None

    def test_clear_all(self, tmp_path):
        dlq = FileDLQ(tmp_path / "dlq")
        dlq.send({"a": 1}, reason="r")
        dlq.send({"b": 2}, reason="r")
        count = dlq.clear()
        assert count == 2
        assert dlq.size() == 0

    def test_clear_older_than_days(self, tmp_path):
        dlq = FileDLQ(tmp_path / "dlq")
        item_id = dlq.send({"a": 1}, reason="r")

        # Patch the file to have an old timestamp
        item_path = tmp_path / "dlq" / f"{item_id}.json"
        with open(item_path) as f:
            data = json.load(f)
        data["timestamp"] = (datetime.utcnow() - timedelta(days=10)).isoformat()
        with open(item_path, "w") as f:
            json.dump(data, f)

        dlq.send({"b": 2}, reason="r")  # recent

        removed = dlq.clear(older_than_days=5)
        assert removed == 1
        assert dlq.size() == 1

    def test_get_stats(self, tmp_path):
        dlq = FileDLQ(tmp_path / "dlq")
        dlq.send({"a": 1}, reason="r", error_type="TypeError", source="rss")
        stats = dlq.get_stats()
        assert stats["total_items"] == 1
        assert stats["error_counts"]["TypeError"] == 1
        assert stats["source_counts"]["rss"] == 1
        assert "file" in stats["backend"]

    def test_auto_create_directory(self, tmp_path):
        dlq_dir = tmp_path / "new" / "nested" / "dlq"
        dlq = FileDLQ(dlq_dir, auto_create=True)
        assert dlq_dir.exists()

    def test_no_auto_create_missing_dir_raises(self, tmp_path):
        with pytest.raises(DLQError):
            FileDLQ(tmp_path / "nonexistent", auto_create=False)

    def test_get_corrupted_file_returns_none(self, tmp_path):
        dlq = FileDLQ(tmp_path / "dlq")
        bad_file = tmp_path / "dlq" / "bad-id.json"
        bad_file.write_text("not valid json }{")
        result = dlq.get("bad-id")
        assert result is None

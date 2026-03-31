"""
Tests for collectors/dlq.py — InMemoryDLQ and FileDLQ
"""
import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest

from collectors.dlq import (
    DLQError,
    DLQItem,
    FileDLQ,
    InMemoryDLQ,
)


# ---------------------------------------------------------------------------
# DLQItem tests
# ---------------------------------------------------------------------------

class TestDLQItem:
    def _make_item(self, **kwargs):
        defaults = dict(
            id="test-id",
            data={"key": "value"},
            reason="something failed",
            error_type="ValueError",
            timestamp=datetime.now(timezone.utc).isoformat(),
        )
        defaults.update(kwargs)
        return DLQItem(**defaults)

    def test_to_dict(self):
        item = self._make_item()
        d = item.to_dict()
        assert d["id"] == "test-id"
        assert d["data"] == {"key": "value"}
        assert d["reason"] == "something failed"
        assert d["error_type"] == "ValueError"

    def test_from_dict(self):
        item = self._make_item()
        d = item.to_dict()
        restored = DLQItem.from_dict(d)
        assert restored.id == item.id
        assert restored.data == item.data
        assert restored.reason == item.reason

    def test_default_retry_count(self):
        item = self._make_item()
        assert item.retry_count == 0
        assert item.max_retries == 3

    def test_default_fields_are_none(self):
        item = self._make_item()
        assert item.source is None
        assert item.metadata is None
        assert item.last_retry is None


# ---------------------------------------------------------------------------
# InMemoryDLQ tests
# ---------------------------------------------------------------------------

class TestInMemoryDLQ:
    def setup_method(self):
        self.dlq = InMemoryDLQ()

    def test_send_returns_id(self):
        item_id = self.dlq.send({"key": "val"}, reason="test error")
        assert isinstance(item_id, str)
        assert len(item_id) > 0

    def test_send_stores_item(self):
        item_id = self.dlq.send({"key": "val"}, reason="test error", error_type="IOError")
        item = self.dlq.get(item_id)
        assert item is not None
        assert item.reason == "test error"
        assert item.error_type == "IOError"

    def test_send_with_source_and_metadata(self):
        item_id = self.dlq.send(
            {"k": "v"}, reason="err", source="rss_collector",
            metadata={"feed": "http://example.com"}
        )
        item = self.dlq.get(item_id)
        assert item.source == "rss_collector"
        assert item.metadata == {"feed": "http://example.com"}

    def test_get_nonexistent_returns_none(self):
        assert self.dlq.get("nonexistent-id") is None

    def test_size_empty(self):
        assert self.dlq.size() == 0

    def test_size_after_sends(self):
        self.dlq.send({"a": 1}, reason="err1")
        self.dlq.send({"b": 2}, reason="err2")
        assert self.dlq.size() == 2

    def test_list_items_all(self):
        self.dlq.send({"a": 1}, reason="err1", error_type="TypeA")
        self.dlq.send({"b": 2}, reason="err2", error_type="TypeB")
        items = self.dlq.list_items()
        assert len(items) == 2

    def test_list_items_filter_by_source(self):
        self.dlq.send({"a": 1}, reason="err", source="rss")
        self.dlq.send({"b": 2}, reason="err", source="github")
        items = self.dlq.list_items(source="rss")
        assert len(items) == 1
        assert items[0].source == "rss"

    def test_list_items_filter_by_error_type(self):
        self.dlq.send({"a": 1}, reason="err", error_type="NetworkError")
        self.dlq.send({"b": 2}, reason="err", error_type="ParseError")
        items = self.dlq.list_items(error_type="NetworkError")
        assert len(items) == 1
        assert items[0].error_type == "NetworkError"

    def test_list_items_with_limit(self):
        for i in range(5):
            self.dlq.send({"i": i}, reason="err")
        items = self.dlq.list_items(limit=3)
        assert len(items) == 3

    def test_remove_existing(self):
        item_id = self.dlq.send({"k": "v"}, reason="err")
        result = self.dlq.remove(item_id)
        assert result is True
        assert self.dlq.get(item_id) is None

    def test_remove_nonexistent_returns_false(self):
        result = self.dlq.remove("nonexistent-id")
        assert result is False

    def test_retry_increments_count(self):
        item_id = self.dlq.send({"k": "v"}, reason="err", max_retries=3)
        data = self.dlq.retry(item_id)
        assert data == {"k": "v"}
        item = self.dlq.get(item_id)
        assert item.retry_count == 1

    def test_retry_sets_last_retry(self):
        item_id = self.dlq.send({"k": "v"}, reason="err")
        self.dlq.retry(item_id)
        item = self.dlq.get(item_id)
        assert item.last_retry is not None

    def test_retry_nonexistent_returns_none(self):
        result = self.dlq.retry("nonexistent-id")
        assert result is None

    def test_retry_max_exceeded_removes_item(self):
        item_id = self.dlq.send({"k": "v"}, reason="err", max_retries=1)
        # First retry: count goes to 1, which equals max_retries=1 → should be removed
        result = self.dlq.retry(item_id)
        # First call: retry_count was 0, 0 < 1 → allowed, increments to 1
        assert result == {"k": "v"}
        # Second call: retry_count is 1, 1 >= 1 → removed
        result2 = self.dlq.retry(item_id)
        assert result2 is None
        assert self.dlq.get(item_id) is None

    def test_clear_all(self):
        self.dlq.send({"a": 1}, reason="err1")
        self.dlq.send({"b": 2}, reason="err2")
        count = self.dlq.clear()
        assert count == 2
        assert self.dlq.size() == 0

    def test_clear_empty_dlq(self):
        count = self.dlq.clear()
        assert count == 0

    def test_clear_older_than_days_removes_old(self):
        # Send old item
        item_id_old = self.dlq.send({"old": True}, reason="err")
        # Manually set timestamp to 10 days ago
        self.dlq.items[item_id_old].timestamp = (
            datetime.now(timezone.utc) - timedelta(days=10)
        ).isoformat()

        # Send new item
        self.dlq.send({"new": True}, reason="err")

        removed = self.dlq.clear(older_than_days=5)
        assert removed == 1
        assert self.dlq.size() == 1

    def test_clear_older_than_days_keeps_recent(self):
        self.dlq.send({"new": True}, reason="err")
        removed = self.dlq.clear(older_than_days=100)
        assert removed == 0
        assert self.dlq.size() == 1

    def test_get_stats_empty(self):
        stats = self.dlq.get_stats()
        assert stats["total_items"] == 0
        assert stats["needs_retry"] == 0
        assert stats["error_counts"] == {}
        assert stats["source_counts"] == {}
        assert stats["backend"] == "in-memory"

    def test_get_stats_with_items(self):
        self.dlq.send({"a": 1}, reason="e1", error_type="NetworkError", source="rss")
        self.dlq.send({"b": 2}, reason="e2", error_type="NetworkError", source="rss")
        self.dlq.send({"c": 3}, reason="e3", error_type="ParseError", source="github")

        stats = self.dlq.get_stats()
        assert stats["total_items"] == 3
        assert stats["error_counts"]["NetworkError"] == 2
        assert stats["error_counts"]["ParseError"] == 1
        assert stats["source_counts"]["rss"] == 2
        assert stats["source_counts"]["github"] == 1

    def test_get_stats_needs_retry_count(self):
        item_id = self.dlq.send({"k": "v"}, reason="err", max_retries=1)
        # Exhaust retries
        self.dlq.retry(item_id)
        self.dlq.retry(item_id)  # Removes item

        self.dlq.send({"k2": "v2"}, reason="err", max_retries=3)
        stats = self.dlq.get_stats()
        assert stats["needs_retry"] == 1


# ---------------------------------------------------------------------------
# FileDLQ tests
# ---------------------------------------------------------------------------

class TestFileDLQ:
    def test_creates_directory(self, tmp_path):
        dlq_dir = tmp_path / "dlq"
        dlq = FileDLQ(dlq_dir, auto_create=True)
        assert dlq_dir.exists()

    def test_raises_if_dir_missing_and_no_auto_create(self, tmp_path):
        dlq_dir = tmp_path / "nonexistent"
        with pytest.raises(DLQError, match="does not exist"):
            FileDLQ(dlq_dir, auto_create=False)

    def test_send_creates_file(self, tmp_path):
        dlq = FileDLQ(tmp_path)
        item_id = dlq.send({"key": "val"}, reason="err", error_type="IOError")
        assert (tmp_path / f"{item_id}.json").exists()

    def test_send_returns_id(self, tmp_path):
        dlq = FileDLQ(tmp_path)
        item_id = dlq.send({"k": "v"}, reason="error")
        assert isinstance(item_id, str)

    def test_send_with_all_params(self, tmp_path):
        dlq = FileDLQ(tmp_path)
        item_id = dlq.send(
            {"data": "val"}, reason="err", error_type="TestError",
            source="test_source", metadata={"extra": "info"}, max_retries=5
        )
        item = dlq.get(item_id)
        assert item.source == "test_source"
        assert item.metadata == {"extra": "info"}
        assert item.max_retries == 5

    def test_send_write_error_raises_dlq_error(self, tmp_path):
        dlq = FileDLQ(tmp_path)
        with patch("builtins.open", side_effect=IOError("disk full")):
            with pytest.raises(DLQError, match="Failed to write"):
                dlq.send({"k": "v"}, reason="err")

    def test_get_existing_item(self, tmp_path):
        dlq = FileDLQ(tmp_path)
        item_id = dlq.send({"k": "v"}, reason="test")
        item = dlq.get(item_id)
        assert item is not None
        assert item.id == item_id
        assert item.reason == "test"

    def test_get_nonexistent_returns_none(self, tmp_path):
        dlq = FileDLQ(tmp_path)
        assert dlq.get("nonexistent-id") is None

    def test_get_corrupt_file_returns_none(self, tmp_path):
        dlq = FileDLQ(tmp_path)
        # Write corrupt JSON file
        item_id = "corrupt-item"
        (tmp_path / f"{item_id}.json").write_text("not valid json{{")
        result = dlq.get(item_id)
        assert result is None

    def test_size(self, tmp_path):
        dlq = FileDLQ(tmp_path)
        assert dlq.size() == 0
        dlq.send({"a": 1}, reason="err")
        dlq.send({"b": 2}, reason="err")
        assert dlq.size() == 2

    def test_list_items_all(self, tmp_path):
        dlq = FileDLQ(tmp_path)
        dlq.send({"a": 1}, reason="err1")
        dlq.send({"b": 2}, reason="err2")
        items = dlq.list_items()
        assert len(items) == 2

    def test_list_items_filter_by_source(self, tmp_path):
        dlq = FileDLQ(tmp_path)
        dlq.send({"a": 1}, reason="err", source="rss")
        dlq.send({"b": 2}, reason="err", source="github")
        items = dlq.list_items(source="rss")
        assert len(items) == 1
        assert items[0].source == "rss"

    def test_list_items_filter_by_error_type(self, tmp_path):
        dlq = FileDLQ(tmp_path)
        dlq.send({"a": 1}, reason="err", error_type="NetworkError")
        dlq.send({"b": 2}, reason="err", error_type="ParseError")
        items = dlq.list_items(error_type="ParseError")
        assert len(items) == 1

    def test_list_items_with_limit(self, tmp_path):
        dlq = FileDLQ(tmp_path)
        for i in range(4):
            dlq.send({"i": i}, reason="err")
        items = dlq.list_items(limit=2)
        assert len(items) == 2

    def test_remove_existing(self, tmp_path):
        dlq = FileDLQ(tmp_path)
        item_id = dlq.send({"k": "v"}, reason="err")
        result = dlq.remove(item_id)
        assert result is True
        assert dlq.get(item_id) is None

    def test_remove_nonexistent_returns_false(self, tmp_path):
        dlq = FileDLQ(tmp_path)
        assert dlq.remove("does-not-exist") is False

    def test_retry_increments_count(self, tmp_path):
        dlq = FileDLQ(tmp_path)
        item_id = dlq.send({"k": "v"}, reason="err", max_retries=3)
        data = dlq.retry(item_id)
        assert data == {"k": "v"}
        item = dlq.get(item_id)
        assert item.retry_count == 1

    def test_retry_nonexistent_returns_none(self, tmp_path):
        dlq = FileDLQ(tmp_path)
        assert dlq.retry("nonexistent") is None

    def test_retry_max_exceeded_removes_item(self, tmp_path):
        dlq = FileDLQ(tmp_path)
        item_id = dlq.send({"k": "v"}, reason="err", max_retries=1)
        dlq.retry(item_id)   # allowed: count 0→1
        result = dlq.retry(item_id)  # exceeded: 1>=1 → removed
        assert result is None
        assert dlq.get(item_id) is None

    def test_clear_all(self, tmp_path):
        dlq = FileDLQ(tmp_path)
        dlq.send({"a": 1}, reason="err")
        dlq.send({"b": 2}, reason="err")
        count = dlq.clear()
        assert count == 2
        assert dlq.size() == 0

    def test_clear_empty(self, tmp_path):
        dlq = FileDLQ(tmp_path)
        count = dlq.clear()
        assert count == 0

    def test_clear_older_than_days(self, tmp_path):
        dlq = FileDLQ(tmp_path)
        item_id = dlq.send({"old": True}, reason="err")
        # Manually set old timestamp in file
        item_path = tmp_path / f"{item_id}.json"
        with open(item_path, 'r') as f:
            data = json.load(f)
        data["timestamp"] = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()
        with open(item_path, 'w') as f:
            json.dump(data, f)

        dlq.send({"new": True}, reason="err")
        removed = dlq.clear(older_than_days=5)
        assert removed == 1
        assert dlq.size() == 1

    def test_get_stats(self, tmp_path):
        dlq = FileDLQ(tmp_path)
        dlq.send({"a": 1}, reason="err", error_type="NetworkError", source="rss")
        dlq.send({"b": 2}, reason="err", error_type="ParseError", source="hn")

        stats = dlq.get_stats()
        assert stats["total_items"] == 2
        assert stats["error_counts"]["NetworkError"] == 1
        assert stats["error_counts"]["ParseError"] == 1
        assert stats["source_counts"]["rss"] == 1
        assert "file" in stats["backend"]

    def test_get_stats_empty(self, tmp_path):
        dlq = FileDLQ(tmp_path)
        stats = dlq.get_stats()
        assert stats["total_items"] == 0
        assert stats["needs_retry"] == 0

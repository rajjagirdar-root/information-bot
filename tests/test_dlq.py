"""
Tests for Dead Letter Queue (DLQ) module.

Covers:
- Sending items to DLQ
- Retrieving items from DLQ
- Retry mechanisms
- Max retries exceeded
- Filtering by source/error type
- Clearing old items
- Both in-memory and file-based backends
- Statistics and reporting
"""

import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from collectors.dlq import (
    DLQError,
    DLQItem,
    FileDLQ,
    InMemoryDLQ,
)


def test_basic_send_and_get():
    """Test basic send and get operations."""
    dlq = InMemoryDLQ()
    item_data = {"id": 1, "title": "Test Item"}
    reason = "Validation failed"
    error_type = "ValidationError"
    item_id = dlq.send(data=item_data, reason=reason, error_type=error_type, source="TestCollector")
    assert item_id
    dlq_item = dlq.get(item_id)
    assert dlq_item is not None
    assert dlq_item.data == item_data
    assert dlq_item.reason == reason
    assert dlq_item.error_type == error_type


def test_retry_mechanism():
    """Test retry mechanism."""
    dlq = InMemoryDLQ()
    item_id = dlq.send(data={"id": 1}, reason="Temporary failure", error_type="NetworkError", max_retries=2)
    assert dlq.get(item_id).retry_count == 0
    assert dlq.retry(item_id) is not None
    assert dlq.get(item_id).retry_count == 1
    assert dlq.retry(item_id) is not None
    assert dlq.get(item_id).retry_count == 2
    assert dlq.retry(item_id) is None
    assert dlq.get(item_id) is None


def test_list_and_filter():
    """Test listing and filtering items."""
    dlq = InMemoryDLQ()
    rows = [
        {"data": {"id": 1}, "error_type": "ValidationError", "source": "CollectorA"},
        {"data": {"id": 2}, "error_type": "NetworkError", "source": "CollectorB"},
        {"data": {"id": 3}, "error_type": "ValidationError", "source": "CollectorA"},
        {"data": {"id": 4}, "error_type": "ParseError", "source": "CollectorC"},
    ]
    for row in rows:
        dlq.send(data=row["data"], reason="Test failure", error_type=row["error_type"], source=row["source"])
    assert len(dlq.list_items()) == 4
    assert len(dlq.list_items(source="CollectorA")) == 2
    assert len(dlq.list_items(error_type="ValidationError")) == 2
    assert len(dlq.list_items(limit=2)) == 2


def test_remove():
    """Test removing items from DLQ."""
    dlq = InMemoryDLQ()
    id1 = dlq.send({"id": 1}, "Error 1", "Error")
    dlq.send({"id": 2}, "Error 2", "Error")
    assert dlq.size() == 2
    assert dlq.remove(id1)
    assert dlq.size() == 1
    assert not dlq.remove(id1)
    assert not dlq.remove("fake-id")


def test_clear():
    """Test clearing DLQ."""
    dlq = InMemoryDLQ()
    for i in range(5):
        dlq.send({"id": i}, f"Error {i}", "Error")
    cleared = dlq.clear()
    assert cleared == 5
    assert dlq.size() == 0


def test_clear_with_age_filter():
    """Test clearing items older than specified age."""
    dlq = InMemoryDLQ()
    id1 = dlq.send({"id": 1}, "Old error", "Error")
    item1 = dlq.get(id1)
    if item1:
        old_time = datetime.now(timezone.utc) - timedelta(days=2)
        item1.timestamp = old_time.isoformat()
    time.sleep(0.01)
    id2 = dlq.send({"id": 2}, "Recent error", "Error")
    cleared = dlq.clear(older_than_days=1)
    assert cleared == 1
    assert dlq.size() == 1
    assert dlq.get(id2) is not None


def test_file_dlq_persistence():
    """Test file-based DLQ persistence."""
    with tempfile.TemporaryDirectory() as tmpdir:
        dlq_dir = Path(tmpdir) / "dlq"
        dlq1 = FileDLQ(dlq_dir)
        item_ids = [
            dlq1.send({"id": i, "title": f"Item {i}"}, f"Error {i}", "TestError", source="TestCollector")
            for i in range(3)
        ]
        assert dlq1.size() == 3
        assert len(list(dlq_dir.glob("*.json"))) == 3
        dlq2 = FileDLQ(dlq_dir)
        assert dlq2.size() == 3
        for item_id in item_ids:
            assert dlq2.get(item_id) is not None


def test_statistics():
    """Test DLQ statistics."""
    dlq = InMemoryDLQ()
    dlq.send({"id": 1}, "Error 1", "ValidationError", source="CollectorA")
    dlq.send({"id": 2}, "Error 2", "ValidationError", source="CollectorB")
    dlq.send({"id": 3}, "Error 3", "NetworkError", source="CollectorA")
    dlq.send({"id": 4}, "Error 4", "ParseError", source="CollectorC")
    stats = dlq.get_stats()
    assert stats["total_items"] == 4
    assert stats["error_counts"]["ValidationError"] == 2
    assert stats["source_counts"]["CollectorA"] == 2


def test_retry_updates_timestamp():
    """Test that retry updates last_retry timestamp."""
    dlq = InMemoryDLQ()
    item_id = dlq.send({"id": 1}, "Test error", "Error", max_retries=2)
    assert dlq.get(item_id).last_retry is None
    dlq.retry(item_id)
    assert dlq.get(item_id).last_retry is not None


def test_metadata():
    """Test metadata storage."""
    dlq = InMemoryDLQ()
    metadata = {"collector_version": "1.0", "retry_strategy": "exponential", "custom_field": "value"}
    item_id = dlq.send({"id": 1}, "Test error", "Error", metadata=metadata)
    assert dlq.get(item_id).metadata == metadata


def test_dlq_item_serialization():
    """Test DLQItem to_dict and from_dict."""
    dlq_item = DLQItem(
        id="test-id",
        data={"id": 1, "title": "Test"},
        reason="Test failure",
        error_type="TestError",
        timestamp="2024-01-01T00:00:00Z",
        retry_count=2,
        max_retries=3,
        source="TestCollector",
        metadata={"key": "value"},
    )
    restored = DLQItem.from_dict(dlq_item.to_dict())
    assert restored.id == dlq_item.id
    assert restored.data == dlq_item.data
    assert restored.retry_count == dlq_item.retry_count

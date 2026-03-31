#!/usr/bin/env python3
"""
Tests for Dead Letter Queue (DLQ) module.

Tests DLQ behavior including:
- Sending items to DLQ
- Retrieving items from DLQ
- Retry mechanisms
- Max retries exceeded
- Filtering by source/error type
- Clearing old items
- Both in-memory and file-based backends
- Statistics and reporting
"""

import json
import sys
import tempfile
import time
from pathlib import Path

from collectors.dlq import (
    DeadLetterQueue,
    InMemoryDLQ,
    FileDLQ,
    DLQItem,
    DLQError
)


def test_basic_send_and_get():
    """Test basic send and get operations."""
    print("\n=== Test: Basic Send and Get ===")
    
    dlq = InMemoryDLQ()
    
    item_data = {"id": 1, "title": "Test Item"}
    reason = "Validation failed"
    error_type = "ValidationError"
    
    # Send item to DLQ
    item_id = dlq.send(
        data=item_data,
        reason=reason,
        error_type=error_type,
        source="TestCollector"
    )
    
    if not item_id:
        print("✗ Failed to get item ID")
        return False
    print(f"✓ Item sent to DLQ with ID: {item_id}")
    
    # Retrieve item
    dlq_item = dlq.get(item_id)
    
    if not dlq_item:
        print("✗ Failed to retrieve item")
        return False
    
    if dlq_item.data != item_data:
        print(f"✗ Data mismatch: {dlq_item.data}")
        return False
    
    if dlq_item.reason != reason:
        print(f"✗ Reason mismatch: {dlq_item.reason}")
        return False
    
    if dlq_item.error_type != error_type:
        print(f"✗ Error type mismatch: {dlq_item.error_type}")
        return False
    
    print(f"✓ Retrieved item correctly: {dlq_item.error_type} - {dlq_item.reason}")
    return True


def test_retry_mechanism():
    """Test retry mechanism."""
    print("\n=== Test: Retry Mechanism ===")
    
    dlq = InMemoryDLQ()
    
    item_data = {"id": 1, "title": "Test"}
    
    # Send item with max_retries=2
    item_id = dlq.send(
        data=item_data,
        reason="Temporary failure",
        error_type="NetworkError",
        max_retries=2
    )
    
    # Check initial state
    item = dlq.get(item_id)
    if item.retry_count != 0:
        print(f"✗ Initial retry_count should be 0, got {item.retry_count}")
        return False
    print("✓ Initial retry_count: 0")
    
    # First retry
    retry_data = dlq.retry(item_id)
    if not retry_data:
        print("✗ First retry should succeed")
        return False
    
    item = dlq.get(item_id)
    if item.retry_count != 1:
        print(f"✗ After first retry, count should be 1, got {item.retry_count}")
        return False
    print("✓ First retry succeeded (count=1)")
    
    # Second retry
    retry_data = dlq.retry(item_id)
    if not retry_data:
        print("✗ Second retry should succeed")
        return False
    
    item = dlq.get(item_id)
    if item.retry_count != 2:
        print(f"✗ After second retry, count should be 2, got {item.retry_count}")
        return False
    print("✓ Second retry succeeded (count=2)")
    
    # Third retry should fail (max_retries=2)
    retry_data = dlq.retry(item_id)
    if retry_data is not None:
        print("✗ Third retry should fail (max retries exceeded)")
        return False
    
    # Item should be removed
    item = dlq.get(item_id)
    if item is not None:
        print("✗ Item should be removed after max retries exceeded")
        return False
    print("✓ Item removed after max retries exceeded")
    
    return True


def test_list_and_filter():
    """Test listing and filtering items."""
    print("\n=== Test: List and Filter ===")
    
    dlq = InMemoryDLQ()
    
    # Send multiple items
    items = [
        {"data": {"id": 1}, "error_type": "ValidationError", "source": "CollectorA"},
        {"data": {"id": 2}, "error_type": "NetworkError", "source": "CollectorB"},
        {"data": {"id": 3}, "error_type": "ValidationError", "source": "CollectorA"},
        {"data": {"id": 4}, "error_type": "ParseError", "source": "CollectorC"},
    ]
    
    for item in items:
        dlq.send(
            data=item["data"],
            reason="Test failure",
            error_type=item["error_type"],
            source=item["source"]
        )
    
    # List all items
    all_items = dlq.list_items()
    if len(all_items) != 4:
        print(f"✗ Expected 4 items, got {len(all_items)}")
        return False
    print(f"✓ Listed all {len(all_items)} items")
    
    # Filter by source
    collector_a_items = dlq.list_items(source="CollectorA")
    if len(collector_a_items) != 2:
        print(f"✗ Expected 2 items from CollectorA, got {len(collector_a_items)}")
        return False
    print(f"✓ Filtered by source: {len(collector_a_items)} items from CollectorA")
    
    # Filter by error_type
    validation_errors = dlq.list_items(error_type="ValidationError")
    if len(validation_errors) != 2:
        print(f"✗ Expected 2 ValidationErrors, got {len(validation_errors)}")
        return False
    print(f"✓ Filtered by error_type: {len(validation_errors)} ValidationErrors")
    
    # Limit results
    limited_items = dlq.list_items(limit=2)
    if len(limited_items) != 2:
        print(f"✗ Expected 2 items with limit, got {len(limited_items)}")
        return False
    print(f"✓ Limited to {len(limited_items)} items")
    
    return True


def test_remove():
    """Test removing items from DLQ."""
    print("\n=== Test: Remove Items ===")
    
    dlq = InMemoryDLQ()
    
    # Send items
    id1 = dlq.send({"id": 1}, "Error 1", "Error")
    id2 = dlq.send({"id": 2}, "Error 2", "Error")
    
    if dlq.size() != 2:
        print(f"✗ Expected size 2, got {dlq.size()}")
        return False
    print(f"✓ DLQ size: {dlq.size()}")
    
    # Remove first item
    removed = dlq.remove(id1)
    if not removed:
        print("✗ Failed to remove item")
        return False
    
    if dlq.size() != 1:
        print(f"✗ Expected size 1 after removal, got {dlq.size()}")
        return False
    print("✓ Removed item, size now 1")
    
    # Try to remove again (should fail)
    removed_again = dlq.remove(id1)
    if removed_again:
        print("✗ Should not be able to remove same item twice")
        return False
    print("✓ Cannot remove same item twice")
    
    # Remove non-existent item
    removed_fake = dlq.remove("fake-id")
    if removed_fake:
        print("✗ Should not be able to remove non-existent item")
        return False
    print("✓ Cannot remove non-existent item")
    
    return True


def test_clear():
    """Test clearing DLQ."""
    print("\n=== Test: Clear DLQ ===")
    
    dlq = InMemoryDLQ()
    
    # Send items
    for i in range(5):
        dlq.send({"id": i}, f"Error {i}", "Error")
    
    if dlq.size() != 5:
        print(f"✗ Expected size 5, got {dlq.size()}")
        return False
    print(f"✓ DLQ size: {dlq.size()}")
    
    # Clear all
    cleared = dlq.clear()
    if cleared != 5:
        print(f"✗ Expected to clear 5 items, cleared {cleared}")
        return False
    
    if dlq.size() != 0:
        print(f"✗ Expected size 0 after clear, got {dlq.size()}")
        return False
    print(f"✓ Cleared {cleared} items, size now 0")
    
    return True


def test_clear_with_age_filter():
    """Test clearing items older than specified age."""
    print("\n=== Test: Clear Old Items ===")
    
    dlq = InMemoryDLQ()
    
    # Send first item
    id1 = dlq.send({"id": 1}, "Old error", "Error")
    
    # Manually set old timestamp (hack for testing)
    item1 = dlq.get(id1)
    if item1:
        # Set timestamp to 2 days ago
        from datetime import datetime, timedelta, timezone
        old_time = datetime.now(timezone.utc) - timedelta(days=2)
        item1.timestamp = old_time.isoformat()
    
    # Wait a tiny bit and send new item
    time.sleep(0.1)
    id2 = dlq.send({"id": 2}, "Recent error", "Error")
    
    # Clear items older than 1 day
    cleared = dlq.clear(older_than_days=1)
    
    if cleared != 1:
        print(f"✗ Expected to clear 1 old item, cleared {cleared}")
        return False
    print(f"✓ Cleared {cleared} old items")
    
    # Only recent item should remain
    if dlq.size() != 1:
        print(f"✗ Expected 1 item remaining, got {dlq.size()}")
        return False
    
    remaining = dlq.get(id2)
    if not remaining:
        print("✗ Recent item should still exist")
        return False
    print("✓ Recent item still exists")
    
    return True


def test_file_dlq_persistence():
    """Test file-based DLQ persistence."""
    print("\n=== Test: File DLQ Persistence ===")
    
    with tempfile.TemporaryDirectory() as tmpdir:
        dlq_dir = Path(tmpdir) / "dlq"
        
        # Create DLQ and send items
        dlq1 = FileDLQ(dlq_dir)
        
        item_ids = []
        for i in range(3):
            item_id = dlq1.send(
                {"id": i, "title": f"Item {i}"},
                f"Error {i}",
                "TestError",
                source="TestCollector"
            )
            item_ids.append(item_id)
        
        if dlq1.size() != 3:
            print(f"✗ Expected size 3, got {dlq1.size()}")
            return False
        print(f"✓ Created DLQ with {dlq1.size()} items")
        
        # Check files exist
        json_files = list(dlq_dir.glob("*.json"))
        if len(json_files) != 3:
            print(f"✗ Expected 3 JSON files, found {len(json_files)}")
            return False
        print(f"✓ Found {len(json_files)} JSON files on disk")
        
        # Create new DLQ instance from same directory
        dlq2 = FileDLQ(dlq_dir)
        
        if dlq2.size() != 3:
            print(f"✗ Expected size 3 after reload, got {dlq2.size()}")
            return False
        print(f"✓ Reloaded DLQ with {dlq2.size()} items")
        
        # Verify items are correct
        for item_id in item_ids:
            item = dlq2.get(item_id)
            if not item:
                print(f"✗ Item {item_id} not found after reload")
                return False
        print("✓ All items accessible after reload")
    
    return True


def test_statistics():
    """Test DLQ statistics."""
    print("\n=== Test: Statistics ===")
    
    dlq = InMemoryDLQ()
    
    # Send various items
    dlq.send({"id": 1}, "Error 1", "ValidationError", source="CollectorA")
    dlq.send({"id": 2}, "Error 2", "ValidationError", source="CollectorB")
    dlq.send({"id": 3}, "Error 3", "NetworkError", source="CollectorA")
    dlq.send({"id": 4}, "Error 4", "ParseError", source="CollectorC")
    
    stats = dlq.get_stats()
    
    if stats["total_items"] != 4:
        print(f"✗ Expected total_items=4, got {stats['total_items']}")
        return False
    
    if stats["error_counts"]["ValidationError"] != 2:
        print(f"✗ Expected 2 ValidationErrors, got {stats['error_counts'].get('ValidationError')}")
        return False
    
    if stats["source_counts"]["CollectorA"] != 2:
        print(f"✗ Expected 2 items from CollectorA, got {stats['source_counts'].get('CollectorA')}")
        return False
    
    print(f"✓ Statistics correct:")
    print(f"    Total: {stats['total_items']}")
    print(f"    By error: {stats['error_counts']}")
    print(f"    By source: {stats['source_counts']}")
    
    return True


def test_retry_updates_timestamp():
    """Test that retry updates last_retry timestamp."""
    print("\n=== Test: Retry Updates Timestamp ===")
    
    dlq = InMemoryDLQ()
    
    item_id = dlq.send({"id": 1}, "Test error", "Error", max_retries=2)
    
    # Check initial state
    item = dlq.get(item_id)
    if item.last_retry is not None:
        print(f"✗ Initial last_retry should be None, got {item.last_retry}")
        return False
    print("✓ Initial last_retry is None")
    
    # Retry
    dlq.retry(item_id)
    
    # Check last_retry is updated
    item = dlq.get(item_id)
    if item.last_retry is None:
        print("✗ last_retry should be set after retry")
        return False
    print(f"✓ last_retry updated: {item.last_retry}")
    
    return True


def test_metadata():
    """Test metadata storage."""
    print("\n=== Test: Metadata Storage ===")
    
    dlq = InMemoryDLQ()
    
    metadata = {
        "collector_version": "1.0",
        "retry_strategy": "exponential",
        "custom_field": "value"
    }
    
    item_id = dlq.send(
        {"id": 1},
        "Test error",
        "Error",
        metadata=metadata
    )
    
    item = dlq.get(item_id)
    
    if item.metadata != metadata:
        print(f"✗ Metadata mismatch: {item.metadata}")
        return False
    
    print(f"✓ Metadata stored correctly: {item.metadata}")
    return True


def test_dlq_item_serialization():
    """Test DLQItem to_dict and from_dict."""
    print("\n=== Test: DLQItem Serialization ===")
    
    dlq_item = DLQItem(
        id="test-id",
        data={"id": 1, "title": "Test"},
        reason="Test failure",
        error_type="TestError",
        timestamp="2024-01-01T00:00:00Z",
        retry_count=2,
        max_retries=3,
        source="TestCollector",
        metadata={"key": "value"}
    )
    
    # Convert to dict
    item_dict = dlq_item.to_dict()
    
    # Convert back to DLQItem
    restored_item = DLQItem.from_dict(item_dict)
    
    if restored_item.id != dlq_item.id:
        print(f"✗ ID mismatch after serialization")
        return False
    
    if restored_item.data != dlq_item.data:
        print(f"✗ Data mismatch after serialization")
        return False
    
    if restored_item.retry_count != dlq_item.retry_count:
        print(f"✗ retry_count mismatch after serialization")
        return False
    
    print("✓ DLQItem serialization works correctly")
    return True


def run_all_tests():
    """Run all DLQ tests."""
    print("="*60)
    print("DEAD LETTER QUEUE (DLQ) MODULE TESTS")
    print("="*60)
    
    tests = [
        ("Basic Send and Get", test_basic_send_and_get),
        ("Retry Mechanism", test_retry_mechanism),
        ("List and Filter", test_list_and_filter),
        ("Remove Items", test_remove),
        ("Clear DLQ", test_clear),
        ("Clear Old Items", test_clear_with_age_filter),
        ("File DLQ Persistence", test_file_dlq_persistence),
        ("Statistics", test_statistics),
        ("Retry Updates Timestamp", test_retry_updates_timestamp),
        ("Metadata Storage", test_metadata),
        ("DLQItem Serialization", test_dlq_item_serialization),
    ]
    
    passed = 0
    failed = 0
    
    for name, test_func in tests:
        try:
            if test_func():
                passed += 1
            else:
                failed += 1
        except Exception as e:
            print(f"✗ Test '{name}' raised exception: {e}")
            import traceback
            traceback.print_exc()
            failed += 1
    
    print("\n" + "="*60)
    print(f"RESULTS: {passed} passed, {failed} failed")
    print("="*60)
    
    return failed == 0


if __name__ == "__main__":
    success = run_all_tests()
    sys.exit(0 if success else 1)

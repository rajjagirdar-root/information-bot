#!/usr/bin/env python3
"""
Tests for deduplication module.

Tests deduplication scenarios including:
- Duplicate detection
- Different hash strategies (full content, selected fields)
- Multiple storage backends (in-memory, file)
- TTL expiration
- LRU eviction
- Batch filtering
- Hash collisions
"""

import json
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from collectors.deduplication import (
    Deduplicator,
    InMemoryStore,
    FileStore,
    DeduplicationError
)


@dataclass
class TestItem:
    """Test dataclass for deduplication."""
    id: int
    title: str
    content: str


def test_basic_duplicate_detection():
    """Test basic duplicate detection."""
    print("\n=== Test: Basic Duplicate Detection ===")
    
    store = InMemoryStore()
    dedup = Deduplicator(store=store)
    
    item1 = {"id": 1, "title": "Test", "content": "Hello"}
    item2 = {"id": 1, "title": "Test", "content": "Hello"}  # Duplicate
    item3 = {"id": 2, "title": "Other", "content": "World"}  # Different
    
    # First item is new
    if dedup.is_duplicate(item1):
        print("✗ First item should not be duplicate")
        return False
    print("✓ First item is new")
    
    # Mark as seen
    dedup.mark_seen(item1)
    
    # Same item is now duplicate
    if not dedup.is_duplicate(item2):
        print("✗ Second item should be duplicate")
        return False
    print("✓ Second item is duplicate")
    
    # Different item is new
    if dedup.is_duplicate(item3):
        print("✗ Third item should not be duplicate")
        return False
    print("✓ Third item is new")
    
    return True


def test_field_based_hashing():
    """Test deduplication based on specific fields."""
    print("\n=== Test: Field-Based Hashing ===")
    
    # Only hash 'title' and 'link' fields
    store = InMemoryStore()
    dedup = Deduplicator(store=store, hash_fields=["title", "link"])
    
    item1 = {"title": "Test", "link": "http://example.com", "timestamp": "2024-01-01"}
    item2 = {"title": "Test", "link": "http://example.com", "timestamp": "2024-01-02"}  # Different timestamp, same title+link
    item3 = {"title": "Other", "link": "http://example.com", "timestamp": "2024-01-01"}  # Different title
    
    dedup.mark_seen(item1)
    
    # item2 should be duplicate (same title+link, different timestamp)
    if not dedup.is_duplicate(item2):
        print("✗ Item2 should be duplicate (same title+link)")
        return False
    print("✓ Item2 is duplicate (same title+link)")
    
    # item3 should be new (different title)
    if dedup.is_duplicate(item3):
        print("✗ Item3 should be new (different title)")
        return False
    print("✓ Item3 is new (different title)")
    
    return True


def test_batch_filtering():
    """Test filtering duplicates from a batch of items."""
    print("\n=== Test: Batch Filtering ===")
    
    store = InMemoryStore()
    dedup = Deduplicator(store=store)
    
    items = [
        {"id": 1, "title": "A"},
        {"id": 2, "title": "B"},
        {"id": 1, "title": "A"},  # Duplicate within batch
        {"id": 3, "title": "C"},
        {"id": 2, "title": "B"},  # Duplicate within batch
    ]
    
    unique_items = dedup.filter_duplicates(items, mark_as_seen=True)
    
    if len(unique_items) != 3:
        print(f"✗ Expected 3 unique items, got {len(unique_items)}")
        return False
    print(f"✓ Filtered to {len(unique_items)} unique items")
    
    # Verify correct items
    ids = [item["id"] for item in unique_items]
    if sorted(ids) != [1, 2, 3]:
        print(f"✗ Wrong unique items: {ids}")
        return False
    print(f"✓ Correct unique items: {ids}")
    
    # Try same batch again - all should be duplicates
    unique_items_2 = dedup.filter_duplicates(items, mark_as_seen=False)
    
    if len(unique_items_2) != 0:
        print(f"✗ Expected 0 unique items on second pass, got {len(unique_items_2)}")
        return False
    print("✓ All items are duplicates on second pass")
    
    return True


def test_lru_eviction():
    """Test LRU eviction when max_size is exceeded."""
    print("\n=== Test: LRU Eviction ===")
    
    # Store with max size of 3
    store = InMemoryStore(max_size=3)
    dedup = Deduplicator(store=store)
    
    items = [
        {"id": 1, "title": "A"},
        {"id": 2, "title": "B"},
        {"id": 3, "title": "C"},
        {"id": 4, "title": "D"},  # Should evict item 1
        {"id": 5, "title": "E"},  # Should evict item 2
    ]
    
    # Mark all as seen
    for item in items:
        dedup.mark_seen(item)
    
    # Store should have 3 items (newest 3)
    if store.size() != 3:
        print(f"✗ Expected store size 3, got {store.size()}")
        return False
    print(f"✓ Store size: {store.size()}")
    
    # Items 1 and 2 should have been evicted
    if dedup.is_duplicate(items[0]):
        print("✗ Item 1 should have been evicted")
        return False
    print("✓ Item 1 was evicted")
    
    if dedup.is_duplicate(items[1]):
        print("✗ Item 2 should have been evicted")
        return False
    print("✓ Item 2 was evicted")
    
    # Items 3, 4, 5 should still be there
    if not dedup.is_duplicate(items[2]):
        print("✗ Item 3 should still be in store")
        return False
    print("✓ Item 3 still in store")
    
    return True


def test_ttl_expiration():
    """Test TTL-based expiration."""
    print("\n=== Test: TTL Expiration ===")
    
    store = InMemoryStore()
    dedup = Deduplicator(store=store, ttl_seconds=1)  # 1 second TTL
    
    item = {"id": 1, "title": "Test"}
    
    # Mark as seen
    dedup.mark_seen(item)
    
    # Should be duplicate immediately
    if not dedup.is_duplicate(item):
        print("✗ Item should be duplicate immediately")
        return False
    print("✓ Item is duplicate immediately")
    
    # Wait for TTL to expire
    print("  Waiting 1.5 seconds for TTL to expire...")
    time.sleep(1.5)
    
    # Cleanup expired
    removed = dedup.cleanup_expired()
    print(f"  Cleaned up {removed} expired hashes")
    
    # Should not be duplicate anymore
    if dedup.is_duplicate(item):
        print("✗ Item should have expired")
        return False
    print("✓ Item expired after TTL")
    
    return True


def test_file_store_persistence():
    """Test file-based store persistence."""
    print("\n=== Test: File Store Persistence ===")
    
    with tempfile.TemporaryDirectory() as tmpdir:
        file_path = Path(tmpdir) / "hashes.json"
        
        # Create store and add items
        store1 = FileStore(file_path)
        dedup1 = Deduplicator(store=store1)
        
        items = [
            {"id": 1, "title": "A"},
            {"id": 2, "title": "B"},
            {"id": 3, "title": "C"},
        ]
        
        for item in items:
            dedup1.mark_seen(item)
        
        # Save to file
        store1.save()
        print(f"✓ Saved {store1.size()} hashes to file")
        
        # Create new store and load from file
        store2 = FileStore(file_path, auto_load=True)
        dedup2 = Deduplicator(store=store2)
        
        if store2.size() != 3:
            print(f"✗ Expected 3 hashes after reload, got {store2.size()}")
            return False
        print(f"✓ Loaded {store2.size()} hashes from file")
        
        # All items should be duplicates
        for item in items:
            if not dedup2.is_duplicate(item):
                print(f"✗ Item {item} should be duplicate after reload")
                return False
        print("✓ All items are duplicates after reload")
    
    return True


def test_different_hash_algorithms():
    """Test different hash algorithms."""
    print("\n=== Test: Different Hash Algorithms ===")
    
    item = {"id": 1, "title": "Test"}
    
    for algo in ["md5", "sha1", "sha256"]:
        store = InMemoryStore()
        dedup = Deduplicator(store=store, hash_algorithm=algo)
        
        hash1 = dedup.compute_hash(item)
        hash2 = dedup.compute_hash(item)
        
        if hash1 != hash2:
            print(f"✗ {algo}: Hashes should be consistent")
            return False
        
        print(f"✓ {algo}: {hash1[:16]}... (consistent)")
    
    # Verify different algorithms produce different hashes
    dedup_md5 = Deduplicator(hash_algorithm="md5")
    dedup_sha256 = Deduplicator(hash_algorithm="sha256")
    
    hash_md5 = dedup_md5.compute_hash(item)
    hash_sha256 = dedup_sha256.compute_hash(item)
    
    if hash_md5 == hash_sha256:
        print("✗ Different algorithms should produce different hashes")
        return False
    print("✓ Different algorithms produce different hashes")
    
    return True


def test_dataclass_deduplication():
    """Test deduplication with dataclass instances."""
    print("\n=== Test: Dataclass Deduplication ===")
    
    store = InMemoryStore()
    dedup = Deduplicator(store=store)
    
    item1 = TestItem(id=1, title="Test", content="Hello")
    item2 = TestItem(id=1, title="Test", content="Hello")  # Duplicate
    item3 = TestItem(id=2, title="Other", content="World")  # Different
    
    dedup.mark_seen(item1)
    
    if not dedup.is_duplicate(item2):
        print("✗ Item2 should be duplicate")
        return False
    print("✓ Item2 is duplicate")
    
    if dedup.is_duplicate(item3):
        print("✗ Item3 should be new")
        return False
    print("✓ Item3 is new")
    
    return True


def test_empty_items():
    """Test deduplication with edge cases."""
    print("\n=== Test: Edge Cases - Empty Items ===")
    
    store = InMemoryStore()
    dedup = Deduplicator(store=store)
    
    # Empty dict
    empty = {}
    dedup.mark_seen(empty)
    
    if not dedup.is_duplicate(empty):
        print("✗ Empty dict should be duplicate after marking")
        return False
    print("✓ Empty dict deduplication works")
    
    # Empty list
    empty_list = dedup.filter_duplicates([])
    if len(empty_list) != 0:
        print("✗ Empty list should return empty list")
        return False
    print("✓ Empty list handled correctly")
    
    return True


def test_stats():
    """Test deduplication statistics."""
    print("\n=== Test: Statistics ===")
    
    store = InMemoryStore(max_size=100)
    dedup = Deduplicator(
        store=store,
        hash_fields=["title", "link"],
        hash_algorithm="sha256",
        ttl_seconds=3600
    )
    
    # Add some items
    for i in range(5):
        dedup.mark_seen({"title": f"Item {i}", "link": f"http://example.com/{i}"})
    
    stats = dedup.get_stats()
    
    if stats["store_size"] != 5:
        print(f"✗ Expected store_size=5, got {stats['store_size']}")
        return False
    
    if stats["hash_algorithm"] != "sha256":
        print(f"✗ Wrong hash_algorithm: {stats['hash_algorithm']}")
        return False
    
    if stats["hash_fields"] != ["title", "link"]:
        print(f"✗ Wrong hash_fields: {stats['hash_fields']}")
        return False
    
    if stats["ttl_seconds"] != 3600:
        print(f"✗ Wrong ttl_seconds: {stats['ttl_seconds']}")
        return False
    
    print(f"✓ Stats correct: {stats}")
    return True


def test_mark_as_seen_option():
    """Test mark_as_seen parameter in filter_duplicates."""
    print("\n=== Test: mark_as_seen Option ===")
    
    store = InMemoryStore()
    dedup = Deduplicator(store=store)
    
    items = [
        {"id": 1, "title": "A"},
        {"id": 2, "title": "B"},
    ]
    
    # Filter without marking as seen
    unique1 = dedup.filter_duplicates(items, mark_as_seen=False)
    if len(unique1) != 2:
        print(f"✗ Expected 2 unique items, got {len(unique1)}")
        return False
    print("✓ Filtered 2 items without marking")
    
    # Store should be empty
    if store.size() != 0:
        print(f"✗ Store should be empty, has {store.size()} items")
        return False
    print("✓ Store is empty (mark_as_seen=False)")
    
    # Filter again - should still get same items
    unique2 = dedup.filter_duplicates(items, mark_as_seen=True)
    if len(unique2) != 2:
        print(f"✗ Expected 2 unique items again, got {len(unique2)}")
        return False
    print("✓ Filtered 2 items with marking")
    
    # Store should now have items
    if store.size() != 2:
        print(f"✗ Store should have 2 items, has {store.size()}")
        return False
    print("✓ Store has 2 items (mark_as_seen=True)")
    
    # Filter again - should get 0 items
    unique3 = dedup.filter_duplicates(items, mark_as_seen=True)
    if len(unique3) != 0:
        print(f"✗ Expected 0 unique items, got {len(unique3)}")
        return False
    print("✓ All items are duplicates on third pass")
    
    return True


def run_all_tests():
    """Run all deduplication tests."""
    print("="*60)
    print("DEDUPLICATION MODULE TESTS")
    print("="*60)
    
    tests = [
        ("Basic Duplicate Detection", test_basic_duplicate_detection),
        ("Field-Based Hashing", test_field_based_hashing),
        ("Batch Filtering", test_batch_filtering),
        ("LRU Eviction", test_lru_eviction),
        ("TTL Expiration", test_ttl_expiration),
        ("File Store Persistence", test_file_store_persistence),
        ("Different Hash Algorithms", test_different_hash_algorithms),
        ("Dataclass Deduplication", test_dataclass_deduplication),
        ("Empty Items", test_empty_items),
        ("Statistics", test_stats),
        ("mark_as_seen Option", test_mark_as_seen_option),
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

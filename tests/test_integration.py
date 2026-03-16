#!/usr/bin/env python3
"""
Integration Test: Schema Validation + Deduplication + DLQ

Demonstrates how to integrate all three modules in a real collector workflow:
1. Validate incoming data against schema
2. Filter out duplicates
3. Route invalid/failed items to DLQ

This shows the complete data processing pipeline with error handling.
"""

import sys
import tempfile
from pathlib import Path

from collectors.validation import SchemaValidator, ValidationError, get_schema
from collectors.deduplication import Deduplicator, InMemoryStore
from collectors.dlq import FileDLQ


class DataProcessor:
    """
    Example data processor that integrates validation, deduplication, and DLQ.
    
    This demonstrates the recommended pattern for production use.
    """
    
    def __init__(
        self,
        schema_name: str,
        dlq_directory: str,
        dedup_fields: list = None
    ):
        """
        Initialize the processor.
        
        Args:
            schema_name: Name of schema from COMMON_SCHEMAS
            dlq_directory: Directory for dead letter queue
            dedup_fields: Fields to use for deduplication (None = all fields)
        """
        # Get schema
        schema = get_schema(schema_name)
        if not schema:
            raise ValueError(f"Unknown schema: {schema_name}")
        
        # Initialize components
        self.validator = SchemaValidator(schema, strict=False)
        self.deduplicator = Deduplicator(
            store=InMemoryStore(max_size=10000),
            hash_fields=dedup_fields
        )
        self.dlq = FileDLQ(dlq_directory)
        
        self.schema_name = schema_name
        self.stats = {
            "total": 0,
            "valid": 0,
            "invalid": 0,
            "duplicates": 0,
            "processed": 0
        }
    
    def process_batch(self, items: list) -> list:
        """
        Process a batch of items through the full pipeline.
        
        Pipeline:
        1. Validate against schema
        2. Route invalid items to DLQ
        3. Filter duplicates
        4. Return clean, unique items
        
        Args:
            items: List of items to process
            
        Returns:
            List of valid, unique items ready for storage
        """
        self.stats["total"] += len(items)
        
        # Step 1: Validate items
        valid_items = []
        for item in items:
            try:
                if self.validator.validate(item):
                    valid_items.append(item)
                    self.stats["valid"] += 1
                else:
                    # Validation failed (non-strict mode)
                    self.stats["invalid"] += 1
                    self.dlq.send(
                        data=item,
                        reason="Schema validation failed",
                        error_type="ValidationError",
                        source=self.schema_name
                    )
            except ValidationError as e:
                # Validation failed (strict mode or other error)
                self.stats["invalid"] += 1
                self.dlq.send(
                    data=item,
                    reason=str(e),
                    error_type="ValidationError",
                    source=self.schema_name
                )
        
        # Step 2: Filter duplicates
        unique_items = self.deduplicator.filter_duplicates(
            valid_items,
            mark_as_seen=True
        )
        
        duplicates_filtered = len(valid_items) - len(unique_items)
        self.stats["duplicates"] += duplicates_filtered
        self.stats["processed"] += len(unique_items)
        
        return unique_items
    
    def get_stats(self) -> dict:
        """Get processing statistics."""
        return {
            **self.stats,
            "dlq_size": self.dlq.size(),
            "dedup_store_size": self.deduplicator.store.size()
        }


def test_integration_rss_pipeline():
    """Test integration with RSS items."""
    print("\n=== Test: RSS Integration Pipeline ===")
    
    with tempfile.TemporaryDirectory() as tmpdir:
        # Create processor
        processor = DataProcessor(
            schema_name="rss_item",
            dlq_directory=tmpdir,
            dedup_fields=["title", "link"]
        )
        
        # Simulate RSS feed data
        items = [
            # Valid items
            {
                "title": "Article 1",
                "link": "http://example.com/1",
                "feed_url": "http://example.com/feed",
                "feed_title": "Example Feed",
                "published": "2024-01-01T00:00:00Z",
                "fetched_at": "2024-01-01T00:00:00Z"
            },
            {
                "title": "Article 2",
                "link": "http://example.com/2",
                "feed_url": "http://example.com/feed",
                "feed_title": "Example Feed",
                "published": "2024-01-02T00:00:00Z",
                "fetched_at": "2024-01-02T00:00:00Z"
            },
            # Duplicate (same title and link as Article 1)
            {
                "title": "Article 1",
                "link": "http://example.com/1",
                "feed_url": "http://example.com/feed",
                "feed_title": "Example Feed",
                "published": "2024-01-03T00:00:00Z",  # Different timestamp
                "fetched_at": "2024-01-03T00:00:00Z"
            },
            # Invalid (missing required field 'link')
            {
                "title": "Invalid Article",
                "feed_url": "http://example.com/feed",
                "feed_title": "Example Feed",
            },
            # Invalid (missing required field 'feed_url')
            {
                "title": "Another Invalid",
                "link": "http://example.com/invalid",
                "feed_title": "Example Feed",
            },
            # Valid
            {
                "title": "Article 3",
                "link": "http://example.com/3",
                "feed_url": "http://example.com/feed",
                "feed_title": "Example Feed",
                "published": "2024-01-04T00:00:00Z",
                "fetched_at": "2024-01-04T00:00:00Z"
            },
        ]
        
        # Process batch
        valid_unique = processor.process_batch(items)
        
        # Check results
        stats = processor.get_stats()
        
        print(f"Total items: {stats['total']}")
        print(f"Valid items: {stats['valid']}")
        print(f"Invalid items: {stats['invalid']}")
        print(f"Duplicates: {stats['duplicates']}")
        print(f"Processed (final): {stats['processed']}")
        print(f"DLQ size: {stats['dlq_size']}")
        
        # Verify expectations
        if stats["total"] != 6:
            print(f"✗ Expected 6 total items, got {stats['total']}")
            return False
        
        if stats["valid"] != 4:
            print(f"✗ Expected 4 valid items, got {stats['valid']}")
            return False
        
        if stats["invalid"] != 2:
            print(f"✗ Expected 2 invalid items, got {stats['invalid']}")
            return False
        
        if stats["duplicates"] != 1:
            print(f"✗ Expected 1 duplicate, got {stats['duplicates']}")
            return False
        
        if stats["processed"] != 3:
            print(f"✗ Expected 3 processed items, got {stats['processed']}")
            return False
        
        if stats["dlq_size"] != 2:
            print(f"✗ Expected 2 items in DLQ, got {stats['dlq_size']}")
            return False
        
        print("\n✓ Pipeline processed correctly:")
        print(f"  - {stats['valid']} valid items")
        print(f"  - {stats['invalid']} sent to DLQ")
        print(f"  - {stats['duplicates']} duplicates filtered")
        print(f"  - {stats['processed']} final items ready for storage")
        
        # Verify DLQ contents
        dlq_items = processor.dlq.list_items()
        if len(dlq_items) != 2:
            print(f"✗ Expected 2 items in DLQ, got {len(dlq_items)}")
            return False
        
        for dlq_item in dlq_items:
            if dlq_item.error_type != "ValidationError":
                print(f"✗ Expected ValidationError in DLQ, got {dlq_item.error_type}")
                return False
        
        print("\n✓ DLQ contains correct validation errors")
        
        return True


def test_retry_from_dlq():
    """Test retrying items from DLQ after fixing issues."""
    print("\n=== Test: Retry from DLQ ===")
    
    with tempfile.TemporaryDirectory() as tmpdir:
        # Create processor
        processor = DataProcessor(
            schema_name="rss_item",
            dlq_directory=tmpdir
        )
        
        # Invalid item (missing link)
        invalid_item = {
            "title": "Invalid Article",
            "feed_url": "http://example.com/feed",
            "feed_title": "Example Feed",
        }
        
        # Process (will fail validation)
        processor.process_batch([invalid_item])
        
        if processor.dlq.size() != 1:
            print(f"✗ Expected 1 item in DLQ, got {processor.dlq.size()}")
            return False
        print("✓ Invalid item sent to DLQ")
        
        # Get item from DLQ
        dlq_items = processor.dlq.list_items()
        dlq_item = dlq_items[0]
        
        # Fix the item
        fixed_item = dlq_item.data.copy()
        fixed_item["link"] = "http://example.com/fixed"
        
        # Process fixed item
        valid_items = processor.process_batch([fixed_item])
        
        if len(valid_items) != 1:
            print(f"✗ Expected 1 valid item after fix, got {len(valid_items)}")
            return False
        print("✓ Fixed item passed validation")
        
        # Remove from DLQ after successful retry
        processor.dlq.remove(dlq_item.id)
        
        if processor.dlq.size() != 0:
            print(f"✗ DLQ should be empty, has {processor.dlq.size()} items")
            return False
        print("✓ Item removed from DLQ after successful retry")
        
        return True


def test_multiple_batches():
    """Test processing multiple batches with persistent deduplication."""
    print("\n=== Test: Multiple Batches ===")
    
    with tempfile.TemporaryDirectory() as tmpdir:
        processor = DataProcessor(
            schema_name="rss_item",
            dlq_directory=tmpdir,
            dedup_fields=["title", "link"]
        )
        
        # First batch
        batch1 = [
            {
                "title": "Article 1",
                "link": "http://example.com/1",
                "feed_url": "http://example.com/feed",
                "feed_title": "Feed",
                "fetched_at": "2024-01-01T00:00:00Z"
            },
            {
                "title": "Article 2",
                "link": "http://example.com/2",
                "feed_url": "http://example.com/feed",
                "feed_title": "Feed",
                "fetched_at": "2024-01-01T00:00:00Z"
            },
        ]
        
        result1 = processor.process_batch(batch1)
        if len(result1) != 2:
            print(f"✗ Batch 1: Expected 2 items, got {len(result1)}")
            return False
        print(f"✓ Batch 1: Processed {len(result1)} items")
        
        # Second batch (contains duplicate from first batch)
        batch2 = [
            {
                "title": "Article 1",  # Duplicate
                "link": "http://example.com/1",
                "feed_url": "http://example.com/feed",
                "feed_title": "Feed",
                "fetched_at": "2024-01-02T00:00:00Z"
            },
            {
                "title": "Article 3",  # New
                "link": "http://example.com/3",
                "feed_url": "http://example.com/feed",
                "feed_title": "Feed",
                "fetched_at": "2024-01-02T00:00:00Z"
            },
        ]
        
        result2 = processor.process_batch(batch2)
        if len(result2) != 1:
            print(f"✗ Batch 2: Expected 1 item (1 duplicate), got {len(result2)}")
            return False
        print(f"✓ Batch 2: Processed {len(result2)} items (1 duplicate filtered)")
        
        # Check final stats
        stats = processor.get_stats()
        if stats["duplicates"] != 1:
            print(f"✗ Expected 1 total duplicate, got {stats['duplicates']}")
            return False
        print(f"✓ Total duplicates across batches: {stats['duplicates']}")
        
        return True


def run_all_tests():
    """Run all integration tests."""
    print("="*60)
    print("INTEGRATION TESTS: Validation + Deduplication + DLQ")
    print("="*60)
    
    tests = [
        ("RSS Integration Pipeline", test_integration_rss_pipeline),
        ("Retry from DLQ", test_retry_from_dlq),
        ("Multiple Batches", test_multiple_batches),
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

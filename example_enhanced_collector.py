#!/usr/bin/env python3
"""
Enhanced RSS Collector Example

Demonstrates how to integrate validation, deduplication, and DLQ
into an existing collector for production use.

This example shows:
1. Schema validation of collected items
2. Deduplication to prevent duplicates
3. Dead letter queue for failed items
4. Statistics and monitoring
5. DLQ inspection and retry

Usage:
    python example_enhanced_collector.py [feed_url]
"""

import sys
import tempfile
from pathlib import Path

from collectors.rss import RSSCollector
from collectors.validation import SchemaValidator, ValidationError, get_schema
from collectors.deduplication import Deduplicator, FileStore
from collectors.dlq import FileDLQ


class EnhancedRSSCollector(RSSCollector):
    """
    RSS collector with validation, deduplication, and DLQ.
    
    Extends the base RSSCollector with data quality features:
    - Validates items against RSS schema
    - Filters out duplicates
    - Routes invalid items to DLQ
    """
    
    def __init__(
        self,
        feed_url: str,
        limit: int = 50,
        timeout: int = 30,
        dedup_store_path: str = None,
        dlq_directory: str = None,
        name: str = None,
        metadata: dict = None
    ):
        """
        Initialize enhanced RSS collector.
        
        Args:
            feed_url: URL of RSS feed
            limit: Max items to fetch
            timeout: HTTP timeout
            dedup_store_path: Path to dedup hash file (None = in-memory)
            dlq_directory: Path to DLQ directory (None = temp)
            name: Collector name
            metadata: Collector metadata
        """
        super().__init__(
            feed_url=feed_url,
            limit=limit,
            timeout=timeout,
            name=name,
            metadata=metadata
        )
        
        # Schema validation
        schema = get_schema("rss_item")
        self.validator = SchemaValidator(schema, strict=False)
        
        # Deduplication (persist hashes to file)
        if dedup_store_path:
            store = FileStore(dedup_store_path)
        else:
            from collectors.deduplication import InMemoryStore
            store = InMemoryStore(max_size=10000)
        
        self.deduplicator = Deduplicator(
            store=store,
            hash_fields=["title", "link"],  # Dedupe by title+link only
            hash_algorithm="md5",
            ttl_seconds=86400  # 24 hour TTL
        )
        
        # Dead letter queue (persist to directory)
        if dlq_directory:
            dlq_dir = Path(dlq_directory)
        else:
            dlq_dir = Path(tempfile.gettempdir()) / "rss_dlq"
        
        self.dlq = FileDLQ(dlq_dir)
        
        # Statistics
        self.stats = {
            "total_fetched": 0,
            "valid": 0,
            "invalid": 0,
            "duplicates": 0,
            "final_items": 0
        }
    
    def parse(self, raw_data):
        """
        Enhanced parse method with validation and deduplication.
        
        Pipeline:
        1. Parse items using base class
        2. Validate against schema
        3. Route invalid items to DLQ
        4. Filter duplicates
        5. Return clean, unique items
        """
        # Step 1: Parse using base class
        items = super().parse(raw_data)
        self.stats["total_fetched"] = len(items)
        
        # Step 2: Validate items
        valid_items = []
        for item in items:
            try:
                if self.validator.validate(item):
                    valid_items.append(item)
                    self.stats["valid"] += 1
                else:
                    # Validation failed (non-strict mode)
                    self.stats["invalid"] += 1
                    self._send_to_dlq(
                        item,
                        "Schema validation failed",
                        "ValidationError"
                    )
            except ValidationError as e:
                self.stats["invalid"] += 1
                self._send_to_dlq(item, str(e), "ValidationError")
        
        # Step 3: Filter duplicates
        unique_items = self.deduplicator.filter_duplicates(
            valid_items,
            mark_as_seen=True
        )
        
        duplicates = len(valid_items) - len(unique_items)
        self.stats["duplicates"] = duplicates
        self.stats["final_items"] = len(unique_items)
        
        # Log statistics
        self._log_stats()
        
        return unique_items
    
    def _send_to_dlq(self, item, reason, error_type):
        """Send failed item to DLQ."""
        self.dlq.send(
            data=item,
            reason=reason,
            error_type=error_type,
            source=self.name,
            metadata={
                "feed_url": self.feed_url,
                "collector": "RSSCollector"
            }
        )
    
    def _log_stats(self):
        """Log collection statistics."""
        import sys
        print("\n" + "="*60, file=sys.stderr)
        print("COLLECTION STATISTICS", file=sys.stderr)
        print("="*60, file=sys.stderr)
        print(f"Fetched:        {self.stats['total_fetched']}", file=sys.stderr)
        print(f"Valid:          {self.stats['valid']}", file=sys.stderr)
        print(f"Invalid (DLQ):  {self.stats['invalid']}", file=sys.stderr)
        print(f"Duplicates:     {self.stats['duplicates']}", file=sys.stderr)
        print(f"Final items:    {self.stats['final_items']}", file=sys.stderr)
        print("="*60, file=sys.stderr)
        
        # DLQ stats
        dlq_stats = self.dlq.get_stats()
        print(f"\nDLQ total:      {dlq_stats['total_items']}", file=sys.stderr)
        print(f"DLQ by type:    {dlq_stats['error_counts']}", file=sys.stderr)
        
        # Dedup stats
        dedup_stats = self.deduplicator.get_stats()
        print(f"\nDedup store:    {dedup_stats['store_size']} hashes", file=sys.stderr)
        print("="*60, file=sys.stderr)
    
    def inspect_dlq(self, limit=10):
        """
        Inspect items in the DLQ.
        
        Args:
            limit: Max items to show
        """
        items = self.dlq.list_items(limit=limit)
        
        print(f"\n{'='*60}")
        print(f"DLQ INSPECTION ({len(items)} items)")
        print('='*60)
        
        for i, item in enumerate(items, 1):
            print(f"\nItem {i}:")
            print(f"  ID:         {item.id}")
            print(f"  Error Type: {item.error_type}")
            print(f"  Reason:     {item.reason}")
            print(f"  Retries:    {item.retry_count}/{item.max_retries}")
            print(f"  Timestamp:  {item.timestamp}")
            print(f"  Data:       {item.data.get('title', 'N/A')}")
        
        print('='*60)
    
    def retry_dlq_items(self):
        """
        Attempt to retry items from DLQ.
        
        This simulates fixing issues and re-processing failed items.
        """
        items = self.dlq.list_items()
        
        print(f"\n{'='*60}")
        print(f"RETRYING DLQ ITEMS ({len(items)} items)")
        print('='*60)
        
        success_count = 0
        failed_count = 0
        
        for item in items:
            if item.retry_count >= item.max_retries:
                print(f"  ✗ {item.id[:8]}... - Max retries exceeded")
                failed_count += 1
                continue
            
            # Retry
            data = self.dlq.retry(item.id)
            if data:
                # Try validation again
                try:
                    if self.validator.validate(data):
                        # Success! Remove from DLQ
                        self.dlq.remove(item.id)
                        print(f"  ✓ {item.id[:8]}... - Retry successful")
                        success_count += 1
                    else:
                        print(f"  ✗ {item.id[:8]}... - Still invalid")
                        failed_count += 1
                except ValidationError:
                    print(f"  ✗ {item.id[:8]}... - Still invalid")
                    failed_count += 1
            else:
                print(f"  ✗ {item.id[:8]}... - Max retries exceeded")
                failed_count += 1
        
        print(f"\nRetry Summary:")
        print(f"  Successful: {success_count}")
        print(f"  Failed:     {failed_count}")
        print('='*60)


def main():
    """Main function."""
    # Parse arguments
    if len(sys.argv) > 1:
        feed_url = sys.argv[1]
    else:
        # Default: Hacker News RSS
        feed_url = "https://hnrss.org/frontpage"
    
    print(f"Enhanced RSS Collector", file=sys.stderr)
    print(f"Feed: {feed_url}\n", file=sys.stderr)
    
    # Create temporary directories for demo
    with tempfile.TemporaryDirectory() as tmpdir:
        dedup_store = Path(tmpdir) / "dedup_hashes.json"
        dlq_dir = Path(tmpdir) / "dlq"
        
        # Create collector
        collector = EnhancedRSSCollector(
            feed_url=feed_url,
            limit=10,
            dedup_store_path=str(dedup_store),
            dlq_directory=str(dlq_dir)
        )
        
        # Run collection
        print("="*60, file=sys.stderr)
        print("RUNNING COLLECTION", file=sys.stderr)
        print("="*60, file=sys.stderr)
        
        result = collector.run()
        
        # Inspect DLQ if there are failures
        if collector.stats["invalid"] > 0:
            collector.inspect_dlq(limit=5)
            
            # Try retrying failed items
            collector.retry_dlq_items()
        
        # Print final JSON result to stdout
        print(result.to_json())


if __name__ == "__main__":
    main()

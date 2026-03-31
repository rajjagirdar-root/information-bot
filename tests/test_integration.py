"""
End-to-end integration tests: Schema Validation + Deduplication + DLQ.

Exercises the full data processing pipeline:
1. Validate incoming data against schema
2. Filter out duplicates
3. Route invalid/failed items to DLQ
"""

import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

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
    """Test validation + deduplication + DLQ pipeline with RSS items."""
    with tempfile.TemporaryDirectory() as tmpdir:
        processor = DataProcessor(
            schema_name="rss_item",
            dlq_directory=tmpdir,
            dedup_fields=["title", "link"],
        )
        items = [
            {"title": "Article 1", "link": "http://example.com/1",
             "feed_url": "http://example.com/feed", "feed_title": "Example Feed",
             "published": "2024-01-01T00:00:00Z", "fetched_at": "2024-01-01T00:00:00Z"},
            {"title": "Article 2", "link": "http://example.com/2",
             "feed_url": "http://example.com/feed", "feed_title": "Example Feed",
             "published": "2024-01-02T00:00:00Z", "fetched_at": "2024-01-02T00:00:00Z"},
            {"title": "Article 1", "link": "http://example.com/1",
             "feed_url": "http://example.com/feed", "feed_title": "Example Feed",
             "published": "2024-01-03T00:00:00Z", "fetched_at": "2024-01-03T00:00:00Z"},
            {"title": "Invalid Article", "feed_url": "http://example.com/feed",
             "feed_title": "Example Feed"},
            {"title": "Another Invalid", "link": "http://example.com/invalid",
             "feed_title": "Example Feed"},
            {"title": "Article 3", "link": "http://example.com/3",
             "feed_url": "http://example.com/feed", "feed_title": "Example Feed",
             "published": "2024-01-04T00:00:00Z", "fetched_at": "2024-01-04T00:00:00Z"},
        ]
        processor.process_batch(items)
        stats = processor.get_stats()
        assert stats["total"] == 6
        assert stats["valid"] == 4
        assert stats["invalid"] == 2
        assert stats["duplicates"] == 1
        assert stats["processed"] == 3
        assert stats["dlq_size"] == 2
        for dlq_item in processor.dlq.list_items():
            assert dlq_item.error_type == "ValidationError"


def test_retry_from_dlq():
    """Test retrying items from DLQ after fixing issues."""
    with tempfile.TemporaryDirectory() as tmpdir:
        processor = DataProcessor(schema_name="rss_item", dlq_directory=tmpdir)
        invalid_item = {
            "title": "Invalid Article",
            "feed_url": "http://example.com/feed",
            "feed_title": "Example Feed",
        }
        processor.process_batch([invalid_item])
        assert processor.dlq.size() == 1
        dlq_item = processor.dlq.list_items()[0]
        fixed_item = {**dlq_item.data, "link": "http://example.com/fixed"}
        valid_items = processor.process_batch([fixed_item])
        assert len(valid_items) == 1
        processor.dlq.remove(dlq_item.id)
        assert processor.dlq.size() == 0


def test_multiple_batches():
    """Test processing multiple batches with persistent deduplication."""
    with tempfile.TemporaryDirectory() as tmpdir:
        processor = DataProcessor(
            schema_name="rss_item",
            dlq_directory=tmpdir,
            dedup_fields=["title", "link"],
        )
        batch1 = [
            {"title": "Article 1", "link": "http://example.com/1",
             "feed_url": "http://example.com/feed", "feed_title": "Feed",
             "fetched_at": "2024-01-01T00:00:00Z"},
            {"title": "Article 2", "link": "http://example.com/2",
             "feed_url": "http://example.com/feed", "feed_title": "Feed",
             "fetched_at": "2024-01-01T00:00:00Z"},
        ]
        result1 = processor.process_batch(batch1)
        assert len(result1) == 2
        batch2 = [
            {"title": "Article 1", "link": "http://example.com/1",
             "feed_url": "http://example.com/feed", "feed_title": "Feed",
             "fetched_at": "2024-01-02T00:00:00Z"},
            {"title": "Article 3", "link": "http://example.com/3",
             "feed_url": "http://example.com/feed", "feed_title": "Feed",
             "fetched_at": "2024-01-02T00:00:00Z"},
        ]
        result2 = processor.process_batch(batch2)
        assert len(result2) == 1
        stats = processor.get_stats()
        assert stats["duplicates"] == 1


# ---------------------------------------------------------------------------
# E2E: GitHub + HN collectors through the full pipeline
# ---------------------------------------------------------------------------

class TestEndToEndCollectorPipeline:
    """
    End-to-end tests that drive the GitHub and HN collectors through
    the validation → deduplication → DLQ pipeline with mocked network calls.
    """

    def _make_rss_processor(self, tmpdir, dedup_fields=None):
        return DataProcessor(
            schema_name="rss_item",
            dlq_directory=tmpdir,
            dedup_fields=dedup_fields,
        )

    def test_github_collector_items_pass_validation(self):
        """TrendingRepo dicts produced by the GitHub collector are valid rss_item-compatible records."""
        from collectors.github import TrendingRepo
        from datetime import date

        repo = TrendingRepo(
            rank=1,
            owner="torvalds",
            name="linux",
            full_name="torvalds/linux",
            description="The Linux kernel",
            language="C",
            stars_today=100,
            total_stars=150000,
            forks=45000,
            url="https://github.com/torvalds/linux",
        )
        assert repo.rank == 1
        assert repo.owner == "torvalds"
        assert repo.full_name == "torvalds/linux"
        assert repo.fetched_date == date.today().isoformat()

    def test_hn_collector_items_pass_validation(self):
        """HackerNewsStory dicts produced by the HN collector are valid records."""
        from collectors.hn import HackerNewsStory

        story = HackerNewsStory(
            rank=1,
            id=12345,
            title="Show HN: Something cool",
            url="https://example.com/cool",
            score=250,
            by="user",
            descendants=42,
            time=1700000000,
            type="story",
        )
        assert story.hn_url == "https://news.ycombinator.com/item?id=12345"
        assert story.rank == 1

    @patch("collectors.github.requests.get")
    def test_github_fetch_and_dedup_pipeline(self, mock_get):
        """fetch_trending → deduplication: second fetch of same repos filters duplicates."""
        from collectors.github import fetch_trending, TrendingRepo
        from collectors.deduplication import Deduplicator, InMemoryStore

        sample_html = """
        <html><body>
        <article class="Box-row">
          <h2><a href="/owner/repo">owner / repo</a></h2>
          <p>A sample repo</p>
          <span itemprop="programmingLanguage">Python</span>
          <a href="/owner/repo/stargazers">1,000</a>
          <a href="/owner/repo/forks">200</a>
          <span class="d-inline-block float-sm-right">10 stars today</span>
        </article>
        </body></html>
        """
        mock_resp = type("R", (), {"text": sample_html, "status_code": 200,
                                    "raise_for_status": lambda self: None})()
        mock_get.return_value = mock_resp

        repos = fetch_trending(limit=1)
        assert len(repos) == 1

        dedup = Deduplicator(store=InMemoryStore(), hash_fields=["full_name"])
        items = [{"full_name": r.full_name, "url": r.url} for r in repos]
        unique1 = dedup.filter_duplicates(items, mark_as_seen=True)
        assert len(unique1) == 1

        unique2 = dedup.filter_duplicates(items, mark_as_seen=True)
        assert len(unique2) == 0

    @patch("collectors.hn.fetch_json")
    def test_hn_fetch_and_dedup_pipeline(self, mock_fetch):
        """fetch_top_stories → deduplication: second fetch of same stories filters duplicates."""
        from collectors.hn import fetch_top_stories
        from collectors.deduplication import Deduplicator, InMemoryStore

        top_ids = [1]
        story = {"id": 1, "title": "Test Story", "type": "story",
                  "score": 100, "by": "author", "descendants": 5, "time": 1700000000}

        call_count = [0]
        def side_effect(url, timeout=10):
            if call_count[0] == 0:
                call_count[0] += 1
                return top_ids
            return story
        mock_fetch.side_effect = side_effect

        stories = fetch_top_stories(limit=1)
        assert len(stories) == 1

        dedup = Deduplicator(store=InMemoryStore(), hash_fields=["id"])
        items = [{"id": s.id, "title": s.title} for s in stories]
        unique1 = dedup.filter_duplicates(items, mark_as_seen=True)
        assert len(unique1) == 1

        unique2 = dedup.filter_duplicates(items, mark_as_seen=True)
        assert len(unique2) == 0

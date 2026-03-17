"""
Tests for collectors/rss.py
"""
import socket
from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest

from collectors.base import FetchError, ParseError
from collectors.rss import RSSCollector, RSSItem


def _make_feed_entry(**kwargs):
    """Create a mock feedparser entry object."""
    entry = MagicMock()
    entry.get = lambda key, default="": kwargs.get(key, default)
    entry.title = kwargs.get("title", "Test Title")
    entry.link = kwargs.get("link", "http://example.com/article")

    # Conditionally set attributes
    if "published" in kwargs:
        entry.published = kwargs["published"]
        del entry.published  # will be handled by hasattr check via spec
    if "summary" in kwargs:
        entry.summary = kwargs["summary"]
    if "author" in kwargs:
        entry.author = kwargs["author"]

    return entry


def _make_feedparser_entry(title="Test Title", link="http://example.com/article",
                            published=None, summary=None, author=None,
                            has_published=False, has_updated=False,
                            has_summary=False, has_author=False, has_author_detail=False):
    """Create a proper mock feedparser entry."""
    entry = MagicMock(spec=[])  # Empty spec — use setattr to control attributes

    def entry_get(key, default=""):
        m = {"title": title, "link": link}
        return m.get(key, default)

    entry.get = entry_get

    if has_published:
        entry.published = published or "Mon, 01 Jan 2024 12:00:00 +0000"
    if has_updated:
        entry.updated = "Mon, 01 Jan 2024 12:00:00 +0000"
    if has_summary:
        entry.summary = summary or "Test summary"
    if has_author:
        entry.author = author or "Test Author"
    if has_author_detail:
        entry.author_detail = {"name": "Detail Author"}

    return entry


def _make_feed(entries=None, feed_title="Test Feed"):
    """Create a mock feedparser feed object."""
    feed = MagicMock()
    feed.bozo = False
    feed.bozo_exception = None
    feed.feed.title = feed_title
    feed.entries = entries or []
    return feed


# ---------------------------------------------------------------------------
# RSSItem dataclass
# ---------------------------------------------------------------------------

class TestRSSItem:
    def test_fields(self):
        item = RSSItem(
            title="Hello", link="http://x.com",
            published="2024-01-01", summary="A summary",
            author="Alice", feed_title="My Feed", feed_url="http://feed.com"
        )
        assert item.title == "Hello"
        assert item.author == "Alice"
        assert item.feed_url == "http://feed.com"

    def test_fetched_at_auto_set(self):
        item = RSSItem(
            title="x", link="x", published=None, summary=None,
            author=None, feed_title="f", feed_url="u"
        )
        datetime.fromisoformat(item.fetched_at)


# ---------------------------------------------------------------------------
# RSSCollector initialization
# ---------------------------------------------------------------------------

class TestRSSCollectorInit:
    def test_defaults(self):
        c = RSSCollector("http://feed.com")
        assert c.feed_url == "http://feed.com"
        assert c.limit == 50
        assert c.timeout == 30

    def test_custom_params(self):
        c = RSSCollector("http://feed.com", limit=10, timeout=5, name="MyRSS")
        assert c.limit == 10
        assert c.timeout == 5
        assert c.name == "MyRSS"


# ---------------------------------------------------------------------------
# RSSCollector.fetch()
# ---------------------------------------------------------------------------

class TestRSSCollectorFetch:
    @patch("collectors.rss.feedparser.parse")
    def test_successful_fetch(self, mock_parse):
        entry = _make_feedparser_entry()
        mock_parse.return_value = _make_feed(entries=[entry])
        c = RSSCollector("http://feed.com")
        result = c.fetch()
        assert result is not None
        mock_parse.assert_called_once()

    @patch("collectors.rss.feedparser.parse")
    def test_bozo_exception_raises_fetch_error(self, mock_parse):
        feed = _make_feed(entries=[_make_feedparser_entry()])
        feed.bozo = True
        feed.bozo_exception = Exception("parse error")
        mock_parse.return_value = feed
        c = RSSCollector("http://feed.com")
        with pytest.raises(FetchError, match="Feed parsing error"):
            c.fetch()

    @patch("collectors.rss.feedparser.parse")
    def test_bozo_without_exception_proceeds(self, mock_parse):
        entry = _make_feedparser_entry()
        feed = _make_feed(entries=[entry])
        feed.bozo = True
        feed.bozo_exception = None
        mock_parse.return_value = feed
        c = RSSCollector("http://feed.com")
        result = c.fetch()
        assert result is not None

    @patch("collectors.rss.feedparser.parse")
    def test_empty_entries_raises_fetch_error(self, mock_parse):
        mock_parse.return_value = _make_feed(entries=[])
        c = RSSCollector("http://feed.com")
        with pytest.raises(FetchError, match="No entries found"):
            c.fetch()

    @patch("collectors.rss.feedparser.parse")
    def test_socket_timeout_raises_fetch_error(self, mock_parse):
        mock_parse.side_effect = socket.timeout("timed out")
        c = RSSCollector("http://feed.com", timeout=1)
        with pytest.raises(FetchError, match="Timeout"):
            c.fetch()

    @patch("collectors.rss.feedparser.parse")
    def test_unexpected_exception_raises_fetch_error(self, mock_parse):
        mock_parse.side_effect = Exception("network error")
        c = RSSCollector("http://feed.com")
        with pytest.raises(FetchError, match="Failed to fetch RSS feed"):
            c.fetch()


# ---------------------------------------------------------------------------
# RSSCollector.parse()
# ---------------------------------------------------------------------------

class TestRSSCollectorParse:
    def _basic_entry(self):
        return _make_feedparser_entry(
            title="Test Title",
            link="http://example.com/article",
            has_published=True,
            has_summary=True,
            has_author=True,
        )

    def _minimal_entry(self):
        """Entry with no optional attributes."""
        return _make_feedparser_entry(title="Minimal", link="http://m.com")

    def test_parse_basic_entry(self):
        feed = _make_feed(entries=[self._basic_entry()])
        c = RSSCollector("http://feed.com")
        items = c.parse(feed)
        assert len(items) == 1
        assert items[0]["title"] == "Test Title"
        assert items[0]["link"] == "http://example.com/article"
        assert items[0]["feed_url"] == "http://feed.com"

    def test_parse_respects_limit(self):
        entries = [self._basic_entry() for _ in range(10)]
        feed = _make_feed(entries=entries)
        c = RSSCollector("http://feed.com", limit=3)
        items = c.parse(feed)
        assert len(items) == 3

    def test_parse_uses_feed_title(self):
        feed = _make_feed(entries=[self._basic_entry()], feed_title="My Blog")
        c = RSSCollector("http://feed.com")
        items = c.parse(feed)
        assert items[0]["feed_title"] == "My Blog"

    def test_parse_minimal_entry_no_optional_fields(self):
        entry = self._minimal_entry()
        feed = _make_feed(entries=[entry])
        c = RSSCollector("http://feed.com")
        items = c.parse(feed)
        assert len(items) == 1
        assert items[0]["published"] is None
        assert items[0]["summary"] is None
        assert items[0]["author"] is None

    def test_parse_entry_with_published(self):
        entry = _make_feedparser_entry(
            title="Article", link="http://a.com",
            has_published=True, published="Tue, 01 Jan 2024 00:00:00 +0000"
        )
        feed = _make_feed(entries=[entry])
        c = RSSCollector("http://feed.com")
        items = c.parse(feed)
        assert items[0]["published"] is not None

    def test_parse_entry_with_updated_fallback(self):
        entry = _make_feedparser_entry(
            title="Article", link="http://a.com",
            has_updated=True
        )
        feed = _make_feed(entries=[entry])
        c = RSSCollector("http://feed.com")
        items = c.parse(feed)
        assert items[0]["published"] is not None

    def test_parse_entry_with_summary(self):
        entry = _make_feedparser_entry(
            title="Article", link="http://a.com",
            has_summary=True, summary="A great article"
        )
        feed = _make_feed(entries=[entry])
        c = RSSCollector("http://feed.com")
        items = c.parse(feed)
        assert items[0]["summary"] == "A great article"

    def test_parse_entry_with_author(self):
        entry = _make_feedparser_entry(
            title="Article", link="http://a.com",
            has_author=True, author="John Doe"
        )
        feed = _make_feed(entries=[entry])
        c = RSSCollector("http://feed.com")
        items = c.parse(feed)
        assert items[0]["author"] == "John Doe"

    def test_parse_entry_with_author_detail_fallback(self):
        entry = _make_feedparser_entry(
            title="Article", link="http://a.com",
            has_author_detail=True
        )
        feed = _make_feed(entries=[entry])
        c = RSSCollector("http://feed.com")
        items = c.parse(feed)
        assert items[0]["author"] == "Detail Author"

    def test_parse_returns_dicts(self):
        feed = _make_feed(entries=[self._basic_entry()])
        c = RSSCollector("http://feed.com")
        items = c.parse(feed)
        assert all(isinstance(item, dict) for item in items)

    def test_parse_includes_fetched_at(self):
        feed = _make_feed(entries=[self._basic_entry()])
        c = RSSCollector("http://feed.com")
        items = c.parse(feed)
        assert "fetched_at" in items[0]
        datetime.fromisoformat(items[0]["fetched_at"])

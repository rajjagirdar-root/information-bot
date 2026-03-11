"""
RSS Feed Collector

Fetches and parses RSS/Atom feeds using feedparser.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional

import feedparser

from collectors.base import BaseCollector, FetchError, ParseError


@dataclass
class RSSItem:
    title: str
    link: str
    published: Optional[str]
    summary: Optional[str]
    author: Optional[str]
    feed_title: str
    feed_url: str
    fetched_at: str = field(default_factory=lambda: datetime.utcnow().isoformat())


class RSSCollector(BaseCollector):
    """
    Collector for RSS/Atom feeds.
    
    Usage:
        collector = RSSCollector(
            feed_url="https://example.com/feed.xml",
            limit=10
        )
        collector.run()
    """
    
    def __init__(
        self,
        feed_url: str,
        limit: int = 50,
        timeout: int = 30,
        name: Optional[str] = None,
        metadata: Optional[dict] = None
    ):
        """
        Initialize RSS collector.
        
        Args:
            feed_url: URL of the RSS/Atom feed to fetch
            limit: Maximum number of items to return
            timeout: HTTP request timeout in seconds
            name: Optional custom name (defaults to "RSSCollector")
            metadata: Optional metadata dict
        """
        super().__init__(name=name, timeout=timeout, metadata=metadata)
        self.feed_url = feed_url
        self.limit = limit
        
    def fetch(self) -> Any:
        """
        Fetch RSS feed using feedparser with timeout support.
        
        Returns:
            Parsed feed object from feedparser
            
        Raises:
            FetchError: If feed fetch or parse fails
        """
        try:
            # feedparser doesn't natively support timeouts, so we use a custom approach
            import socket
            
            # Set socket timeout globally for this operation
            original_timeout = socket.getdefaulttimeout()
            try:
                socket.setdefaulttimeout(self.timeout)
                # feedparser handles both RSS and Atom feeds
                feed = feedparser.parse(self.feed_url)
            finally:
                # Restore original timeout
                socket.setdefaulttimeout(original_timeout)
            
            # Check for parsing errors
            if hasattr(feed, 'bozo') and feed.bozo:
                bozo_exception = getattr(feed, 'bozo_exception', None)
                if bozo_exception:
                    raise FetchError(f"Feed parsing error: {bozo_exception}")
            
            # Check if feed has entries
            if not feed.entries:
                raise FetchError(f"No entries found in feed: {self.feed_url}")
                
            return feed
            
        except socket.timeout:
            raise FetchError(f"Timeout fetching RSS feed from {self.feed_url} after {self.timeout}s")
        except Exception as e:
            if isinstance(e, FetchError):
                raise
            raise FetchError(f"Failed to fetch RSS feed from {self.feed_url}: {e}")
    
    def parse(self, raw_data: Any) -> list[dict]:
        """
        Parse feedparser result into standardized format.
        
        Args:
            raw_data: Parsed feed object from feedparser
            
        Returns:
            List of RSSItem dataclasses converted to dicts
            
        Raises:
            ParseError: If parsing fails
        """
        try:
            feed = raw_data
            items = []
            
            # Get feed-level metadata
            feed_title = getattr(feed.feed, 'title', 'Unknown Feed')
            
            # Parse entries up to limit
            for entry in feed.entries[:self.limit]:
                # Extract published date (handles both RSS and Atom formats)
                published = None
                if hasattr(entry, 'published'):
                    published = entry.published
                elif hasattr(entry, 'updated'):
                    published = entry.updated
                elif hasattr(entry, 'published_parsed') and entry.published_parsed:
                    published = datetime(*entry.published_parsed[:6]).isoformat()
                
                # Extract summary/description
                summary = None
                if hasattr(entry, 'summary'):
                    summary = entry.summary
                elif hasattr(entry, 'description'):
                    summary = entry.description
                
                # Extract author
                author = None
                if hasattr(entry, 'author'):
                    author = entry.author
                elif hasattr(entry, 'author_detail') and 'name' in entry.author_detail:
                    author = entry.author_detail['name']
                
                item = RSSItem(
                    title=entry.get('title', 'No Title'),
                    link=entry.get('link', ''),
                    published=published,
                    summary=summary,
                    author=author,
                    feed_title=feed_title,
                    feed_url=self.feed_url
                )
                
                items.append(item)
            
            # Validate required fields
            from dataclasses import asdict
            dict_items = [asdict(item) for item in items]
            self.validate_data(dict_items, required_fields=['title', 'link', 'feed_url'])
            
            return dict_items
            
        except Exception as e:
            if isinstance(e, ParseError):
                raise
            raise ParseError(f"Failed to parse RSS feed data: {e}")


if __name__ == "__main__":
    import sys
    
    # Example usage - can be customized
    if len(sys.argv) > 1:
        feed_url = sys.argv[1]
        limit = int(sys.argv[2]) if len(sys.argv) > 2 else 50
    else:
        # Default feed for testing
        feed_url = "https://hnrss.org/frontpage"
        limit = 10
    
    collector = RSSCollector(
        feed_url=feed_url,
        limit=limit,
        metadata={"source": "rss", "feed": feed_url}
    )
    collector.run()

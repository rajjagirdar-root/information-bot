"""
Hacker News Top Stories Collector

Fetches top stories from Hacker News via the official Firebase API.
"""

import json
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

HN_API_BASE = "https://hacker-news.firebaseio.com/v0"
TOP_STORIES_URL = f"{HN_API_BASE}/topstories.json"
ITEM_URL = f"{HN_API_BASE}/item/{{item_id}}.json"


@dataclass
class HackerNewsStory:
    rank: int
    id: int
    title: str
    url: Optional[str]
    score: int
    by: str
    descendants: int
    time: int
    type: str
    fetched_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    @property
    def hn_url(self) -> str:
        """Return the Hacker News discussion URL."""
        return f"https://news.ycombinator.com/item?id={self.id}"


def fetch_json(url: str, timeout: int = 10) -> Any:
    """
    Fetch and parse JSON from a URL.

    Args:
        url: The URL to fetch.
        timeout: Request timeout in seconds.

    Returns:
        Parsed JSON data (dict, list, or primitive type).
    """
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def fetch_top_stories(
    limit: int = 30,
    timeout: int = 10,
) -> list[HackerNewsStory]:
    """
    Fetch top stories from Hacker News.

    Args:
        limit: Maximum number of stories to return.
        timeout: HTTP request timeout in seconds.

    Returns:
        List of HackerNewsStory dataclasses ordered by rank (1 = top story).
    """
    top_ids: list[int] = fetch_json(TOP_STORIES_URL, timeout=timeout)[:limit]

    stories: list[HackerNewsStory] = []
    for rank, item_id in enumerate(top_ids, start=1):
        story_data = fetch_json(ITEM_URL.format(item_id=item_id), timeout=timeout)
        if story_data and story_data.get("type") == "story":
            stories.append(_parse_story(story_data, rank))

    return stories


def _parse_story(data: dict[str, Any], rank: int) -> HackerNewsStory:
    """
    Parse raw HN API response into a HackerNewsStory dataclass.

    Args:
        data: Raw story data from HN API.
        rank: The rank/position of this story in the top stories list.

    Returns:
        HackerNewsStory instance.
    """
    return HackerNewsStory(
        rank=rank,
        id=data.get("id", 0),
        title=data.get("title", ""),
        url=data.get("url"),  # May be None for Ask HN, etc.
        score=data.get("score", 0),
        by=data.get("by", ""),
        descendants=data.get("descendants", 0),
        time=data.get("time", 0),
        type=data.get("type", "story"),
    )


if __name__ == "__main__":
    stories = fetch_top_stories(limit=30)
    print(
        json.dumps(
            [
                {
                    "rank": s.rank,
                    "id": s.id,
                    "title": s.title,
                    "url": s.url,
                    "hn_url": s.hn_url,
                    "score": s.score,
                    "by": s.by,
                    "descendants": s.descendants,
                    "time": s.time,
                    "type": s.type,
                    "fetched_at": s.fetched_at,
                }
                for s in stories
            ],
            indent=2,
        )
    )

"""
Tests for collectors/hn.py

Covers:
- HackerNewsStory dataclass and hn_url property
- fetch_json helper
- _parse_story helper
- fetch_top_stories with mocked urllib
"""

import json
from datetime import datetime
from io import BytesIO
from unittest.mock import MagicMock, call, patch

import pytest

from collectors.hn import (
    HackerNewsStory,
    _parse_story,
    fetch_json,
    fetch_top_stories,
)


# ---------------------------------------------------------------------------
# HackerNewsStory
# ---------------------------------------------------------------------------

class TestHackerNewsStory:
    def _make_story(self, **kwargs):
        defaults = dict(
            rank=1,
            id=12345,
            title="Test Story",
            url="https://example.com/story",
            score=100,
            by="testuser",
            descendants=42,
            time=1700000000,
            type="story",
        )
        defaults.update(kwargs)
        return HackerNewsStory(**defaults)

    def test_hn_url(self):
        story = self._make_story(id=99999)
        assert story.hn_url == "https://news.ycombinator.com/item?id=99999"

    def test_fetched_at_is_set(self):
        story = self._make_story()
        assert story.fetched_at  # not empty

    def test_url_can_be_none(self):
        story = self._make_story(url=None)
        assert story.url is None

    def test_all_fields_accessible(self):
        story = self._make_story()
        assert story.rank == 1
        assert story.score == 100
        assert story.by == "testuser"
        assert story.descendants == 42


# ---------------------------------------------------------------------------
# _parse_story
# ---------------------------------------------------------------------------

class TestParseStory:
    def test_parse_full_data(self):
        data = {
            "id": 12345,
            "title": "Show HN: Test",
            "url": "https://test.com",
            "score": 200,
            "by": "author",
            "descendants": 50,
            "time": 1700000000,
            "type": "story",
        }
        story = _parse_story(data, rank=3)
        assert story.rank == 3
        assert story.id == 12345
        assert story.title == "Show HN: Test"
        assert story.url == "https://test.com"
        assert story.score == 200
        assert story.by == "author"
        assert story.descendants == 50
        assert story.time == 1700000000
        assert story.type == "story"

    def test_parse_missing_url(self):
        data = {
            "id": 1,
            "title": "Ask HN: something",
            "score": 10,
            "by": "anon",
            "descendants": 0,
            "time": 123,
            "type": "story",
        }
        story = _parse_story(data, rank=1)
        assert story.url is None

    def test_parse_defaults_for_missing_fields(self):
        story = _parse_story({}, rank=1)
        assert story.id == 0
        assert story.title == ""
        assert story.score == 0
        assert story.by == ""
        assert story.descendants == 0
        assert story.time == 0
        assert story.type == "story"


# ---------------------------------------------------------------------------
# fetch_json
# ---------------------------------------------------------------------------

class TestFetchJson:
    def test_fetches_and_parses_json(self):
        payload = [1, 2, 3]
        encoded = json.dumps(payload).encode("utf-8")

        mock_response = MagicMock()
        mock_response.read.return_value = encoded
        mock_response.__enter__ = lambda s: s
        mock_response.__exit__ = MagicMock(return_value=False)

        with patch("collectors.hn.urllib.request.urlopen", return_value=mock_response):
            result = fetch_json("http://fake.url")

        assert result == [1, 2, 3]

    def test_fetches_dict_response(self):
        payload = {"id": 42, "title": "hello"}
        encoded = json.dumps(payload).encode("utf-8")

        mock_response = MagicMock()
        mock_response.read.return_value = encoded
        mock_response.__enter__ = lambda s: s
        mock_response.__exit__ = MagicMock(return_value=False)

        with patch("collectors.hn.urllib.request.urlopen", return_value=mock_response):
            result = fetch_json("http://fake.url")

        assert result["id"] == 42


# ---------------------------------------------------------------------------
# fetch_top_stories
# ---------------------------------------------------------------------------

class TestFetchTopStories:
    def _mock_urlopen(self, top_ids, stories):
        """
        Build a side_effect for urlopen that returns top_ids first,
        then individual story dicts.
        """
        call_count = [0]

        def side_effect(url, timeout=10):
            idx = call_count[0]
            call_count[0] += 1

            if idx == 0:
                payload = top_ids
            else:
                payload = stories[idx - 1]

            encoded = json.dumps(payload).encode("utf-8")
            mock_resp = MagicMock()
            mock_resp.read.return_value = encoded
            mock_resp.__enter__ = lambda s: s
            mock_resp.__exit__ = MagicMock(return_value=False)
            return mock_resp

        return side_effect

    def test_fetch_returns_stories(self):
        top_ids = [1, 2]
        stories = [
            {"id": 1, "title": "Story 1", "url": "http://s1.com", "score": 10,
             "by": "u1", "descendants": 5, "time": 100, "type": "story"},
            {"id": 2, "title": "Story 2", "url": "http://s2.com", "score": 20,
             "by": "u2", "descendants": 3, "time": 200, "type": "story"},
        ]
        with patch("collectors.hn.urllib.request.urlopen",
                   side_effect=self._mock_urlopen(top_ids, stories)):
            result = fetch_top_stories(limit=2)

        assert len(result) == 2
        assert result[0].rank == 1
        assert result[0].title == "Story 1"
        assert result[1].rank == 2

    def test_fetch_skips_non_story_type(self):
        top_ids = [1, 2]
        stories = [
            {"id": 1, "title": "Story 1", "url": "http://s1.com", "score": 10,
             "by": "u1", "descendants": 5, "time": 100, "type": "story"},
            {"id": 2, "title": "A job post", "url": "http://j.com", "score": 5,
             "by": "co", "descendants": 0, "time": 200, "type": "job"},
        ]
        with patch("collectors.hn.urllib.request.urlopen",
                   side_effect=self._mock_urlopen(top_ids, stories)):
            result = fetch_top_stories(limit=2)

        assert len(result) == 1
        assert result[0].title == "Story 1"

    def test_fetch_skips_null_story(self):
        top_ids = [1, 2]
        stories = [
            {"id": 1, "title": "Story 1", "url": "http://s1.com", "score": 10,
             "by": "u1", "descendants": 5, "time": 100, "type": "story"},
            None,  # null response
        ]

        call_count = [0]

        def side_effect(url, timeout=10):
            idx = call_count[0]
            call_count[0] += 1
            if idx == 0:
                payload = top_ids
            else:
                payload = stories[idx - 1]
            encoded = json.dumps(payload).encode("utf-8")
            mock_resp = MagicMock()
            mock_resp.read.return_value = encoded
            mock_resp.__enter__ = lambda s: s
            mock_resp.__exit__ = MagicMock(return_value=False)
            return mock_resp

        with patch("collectors.hn.urllib.request.urlopen", side_effect=side_effect):
            result = fetch_top_stories(limit=2)

        assert len(result) == 1

    def test_fetch_respects_limit(self):
        top_ids = [1, 2, 3, 4, 5]
        stories = [
            {"id": i, "title": f"Story {i}", "url": f"http://s{i}.com",
             "score": i * 10, "by": "u", "descendants": 0, "time": i, "type": "story"}
            for i in range(1, 6)
        ]
        with patch("collectors.hn.urllib.request.urlopen",
                   side_effect=self._mock_urlopen(top_ids[:2], stories[:2])):
            result = fetch_top_stories(limit=2)

        assert len(result) <= 2

    def test_fetch_empty_top_ids(self):
        mock_response = MagicMock()
        mock_response.read.return_value = json.dumps([]).encode("utf-8")
        mock_response.__enter__ = lambda s: s
        mock_response.__exit__ = MagicMock(return_value=False)

        with patch("collectors.hn.urllib.request.urlopen", return_value=mock_response):
            result = fetch_top_stories(limit=30)

        assert result == []

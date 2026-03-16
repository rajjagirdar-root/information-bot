"""
Tests for collectors/hn.py
"""
import json
import urllib.error
from datetime import datetime
from io import BytesIO
from unittest.mock import MagicMock, patch, call

import pytest

from collectors.hn import (
    HackerNewsStory,
    _parse_story,
    fetch_json,
    fetch_top_stories,
    TOP_STORIES_URL,
    ITEM_URL,
)


# ---------------------------------------------------------------------------
# fetch_json tests
# ---------------------------------------------------------------------------

class TestFetchJson:
    def _mock_urlopen(self, data):
        """Create a context-manager mock for urllib.request.urlopen."""
        cm = MagicMock()
        cm.__enter__ = MagicMock(return_value=cm)
        cm.__exit__ = MagicMock(return_value=False)
        if isinstance(data, (dict, list)):
            cm.read.return_value = json.dumps(data).encode("utf-8")
        else:
            cm.read.return_value = data
        return cm

    @patch("collectors.hn.urllib.request.urlopen")
    def test_returns_parsed_json(self, mock_urlopen):
        payload = {"id": 1, "title": "Test"}
        mock_urlopen.return_value = self._mock_urlopen(payload)
        result = fetch_json("http://example.com")
        assert result == payload

    @patch("collectors.hn.urllib.request.urlopen")
    def test_returns_list(self, mock_urlopen):
        ids = [1, 2, 3]
        mock_urlopen.return_value = self._mock_urlopen(ids)
        result = fetch_json("http://example.com")
        assert result == ids

    @patch("collectors.hn.urllib.request.urlopen")
    def test_urlerror_propagates(self, mock_urlopen):
        mock_urlopen.side_effect = urllib.error.URLError("network error")
        with pytest.raises(urllib.error.URLError):
            fetch_json("http://example.com")

    @patch("collectors.hn.urllib.request.urlopen")
    def test_json_decode_error_propagates(self, mock_urlopen):
        cm = MagicMock()
        cm.__enter__ = MagicMock(return_value=cm)
        cm.__exit__ = MagicMock(return_value=False)
        cm.read.return_value = b"not json{{{"
        mock_urlopen.return_value = cm
        with pytest.raises(json.JSONDecodeError):
            fetch_json("http://example.com")

    @patch("collectors.hn.urllib.request.urlopen")
    def test_timeout_parameter_passed(self, mock_urlopen):
        payload = [1, 2]
        mock_urlopen.return_value = self._mock_urlopen(payload)
        fetch_json("http://example.com", timeout=20)
        mock_urlopen.assert_called_once_with("http://example.com", timeout=20)


# ---------------------------------------------------------------------------
# _parse_story tests
# ---------------------------------------------------------------------------

class TestParseStory:
    def _full_data(self):
        return {
            "id": 99999,
            "title": "Show HN: Cool project",
            "url": "https://example.com/cool",
            "score": 250,
            "by": "john_doe",
            "descendants": 42,
            "time": 1700000000,
            "type": "story",
        }

    def test_all_fields_populated(self):
        data = self._full_data()
        story = _parse_story(data, rank=1)
        assert story.rank == 1
        assert story.id == 99999
        assert story.title == "Show HN: Cool project"
        assert story.url == "https://example.com/cool"
        assert story.score == 250
        assert story.by == "john_doe"
        assert story.descendants == 42
        assert story.time == 1700000000
        assert story.type == "story"

    def test_url_may_be_none(self):
        data = self._full_data()
        del data["url"]
        story = _parse_story(data, rank=1)
        assert story.url is None

    def test_defaults_for_missing_fields(self):
        story = _parse_story({}, rank=5)
        assert story.id == 0
        assert story.title == ""
        assert story.url is None
        assert story.score == 0
        assert story.by == ""
        assert story.descendants == 0
        assert story.time == 0
        assert story.type == "story"
        assert story.rank == 5

    def test_fetched_at_is_set(self):
        story = _parse_story({"id": 1, "title": "x", "type": "story"}, rank=1)
        # Should be a valid ISO format datetime string
        datetime.fromisoformat(story.fetched_at)


# ---------------------------------------------------------------------------
# HackerNewsStory dataclass
# ---------------------------------------------------------------------------

class TestHackerNewsStory:
    def _make_story(self, **kwargs):
        defaults = dict(
            rank=1, id=123, title="Test", url="https://example.com",
            score=100, by="author", descendants=10, time=1700000000, type="story"
        )
        defaults.update(kwargs)
        return HackerNewsStory(**defaults)

    def test_hn_url_property(self):
        story = self._make_story(id=42)
        assert story.hn_url == "https://news.ycombinator.com/item?id=42"

    def test_hn_url_with_zero_id(self):
        story = self._make_story(id=0)
        assert story.hn_url == "https://news.ycombinator.com/item?id=0"

    def test_fetched_at_auto_set(self):
        story = self._make_story()
        datetime.fromisoformat(story.fetched_at)

    def test_url_can_be_none(self):
        story = self._make_story(url=None)
        assert story.url is None


# ---------------------------------------------------------------------------
# fetch_top_stories tests
# ---------------------------------------------------------------------------

class TestFetchTopStories:
    def _mock_fetch_json(self, top_ids, stories):
        """Returns a side_effect function for fetch_json."""
        call_count = [0]
        story_iter = iter(stories)

        def side_effect(url, timeout=10):
            if call_count[0] == 0:
                call_count[0] += 1
                return top_ids
            else:
                call_count[0] += 1
                return next(story_iter, None)

        return side_effect

    @patch("collectors.hn.fetch_json")
    def test_returns_stories_in_order(self, mock_fetch):
        top_ids = [1, 2]
        stories = [
            {"id": 1, "title": "Story 1", "type": "story", "score": 100, "by": "a",
             "descendants": 5, "time": 1700000000},
            {"id": 2, "title": "Story 2", "type": "story", "score": 50, "by": "b",
             "descendants": 3, "time": 1700000001},
        ]
        mock_fetch.side_effect = self._mock_fetch_json(top_ids, stories)
        result = fetch_top_stories(limit=2)
        assert len(result) == 2
        assert result[0].title == "Story 1"
        assert result[1].title == "Story 2"

    @patch("collectors.hn.fetch_json")
    def test_non_story_type_filtered(self, mock_fetch):
        top_ids = [1, 2]
        stories = [
            {"id": 1, "title": "Job posting", "type": "job", "score": 0, "by": "x",
             "descendants": 0, "time": 1700000000},
            {"id": 2, "title": "Real story", "type": "story", "score": 50, "by": "y",
             "descendants": 5, "time": 1700000001},
        ]
        mock_fetch.side_effect = self._mock_fetch_json(top_ids, stories)
        result = fetch_top_stories(limit=2)
        assert len(result) == 1
        assert result[0].title == "Real story"

    @patch("collectors.hn.fetch_json")
    def test_none_story_data_filtered(self, mock_fetch):
        top_ids = [1, 2]
        stories = [None, {"id": 2, "title": "Good", "type": "story", "score": 10,
                          "by": "z", "descendants": 0, "time": 1700000000}]
        mock_fetch.side_effect = self._mock_fetch_json(top_ids, stories)
        result = fetch_top_stories(limit=2)
        assert len(result) == 1
        assert result[0].title == "Good"

    @patch("collectors.hn.fetch_json")
    def test_limit_slices_top_ids(self, mock_fetch):
        top_ids = [1, 2, 3, 4, 5]
        stories = [
            {"id": i, "title": f"Story {i}", "type": "story", "score": i,
             "by": "a", "descendants": 0, "time": 1700000000}
            for i in range(1, 4)
        ]
        mock_fetch.side_effect = self._mock_fetch_json(top_ids[:3], stories)
        result = fetch_top_stories(limit=3)
        # Should only have fetched 3 items
        assert len(result) == 3

    @patch("collectors.hn.fetch_json")
    def test_rank_assigned_correctly(self, mock_fetch):
        top_ids = [10, 20, 30]
        stories = [
            {"id": i, "title": f"S{i}", "type": "story", "score": 1,
             "by": "x", "descendants": 0, "time": 1700000000}
            for i in [10, 20, 30]
        ]
        mock_fetch.side_effect = self._mock_fetch_json(top_ids, stories)
        result = fetch_top_stories(limit=3)
        assert result[0].rank == 1
        assert result[1].rank == 2
        assert result[2].rank == 3

    @patch("collectors.hn.fetch_json")
    def test_network_error_propagates(self, mock_fetch):
        mock_fetch.side_effect = urllib.error.URLError("connection refused")
        with pytest.raises(urllib.error.URLError):
            fetch_top_stories()

    @patch("collectors.hn.fetch_json")
    def test_empty_top_ids_returns_empty_list(self, mock_fetch):
        mock_fetch.return_value = []
        result = fetch_top_stories()
        assert result == []
        mock_fetch.assert_called_once()  # Only the top IDs call

"""
Tests for collectors/hn.py and collectors/github.py
"""
import json
from io import BytesIO
from unittest.mock import MagicMock, patch

import pytest

from collectors.hn import (
    HackerNewsStory,
    _parse_story,
    fetch_json,
    fetch_top_stories,
)
from collectors.github import (
    TrendingRepo,
    _parse_int,
    _parse_trending,
    fetch_trending,
)


# ---------------------------------------------------------------------------
# HackerNewsStory dataclass
# ---------------------------------------------------------------------------

class TestHackerNewsStory:
    def test_defaults(self):
        story = HackerNewsStory(
            rank=1, id=12345, title="Test", url="https://example.com",
            score=100, by="user", descendants=10, time=1700000000, type="story"
        )
        assert story.rank == 1
        assert story.id == 12345
        assert story.fetched_at  # auto-populated

    def test_hn_url(self):
        story = HackerNewsStory(
            rank=1, id=99999, title="T", url=None,
            score=0, by="u", descendants=0, time=0, type="story"
        )
        assert story.hn_url == "https://news.ycombinator.com/item?id=99999"

    def test_url_optional(self):
        story = HackerNewsStory(
            rank=2, id=1, title="Ask HN: foo", url=None,
            score=5, by="u", descendants=3, time=1, type="story"
        )
        assert story.url is None


# ---------------------------------------------------------------------------
# fetch_json
# ---------------------------------------------------------------------------

class TestFetchJson:
    def test_returns_parsed_json(self):
        data = [1, 2, 3]
        mock_response = MagicMock()
        mock_response.read.return_value = json.dumps(data).encode()
        mock_response.__enter__ = lambda s: s
        mock_response.__exit__ = MagicMock(return_value=False)

        with patch("urllib.request.urlopen", return_value=mock_response):
            result = fetch_json("http://example.com/api.json")

        assert result == [1, 2, 3]

    def test_returns_dict(self):
        data = {"id": 42, "title": "Story"}
        mock_response = MagicMock()
        mock_response.read.return_value = json.dumps(data).encode()
        mock_response.__enter__ = lambda s: s
        mock_response.__exit__ = MagicMock(return_value=False)

        with patch("urllib.request.urlopen", return_value=mock_response):
            result = fetch_json("http://example.com/item.json")

        assert result["id"] == 42


# ---------------------------------------------------------------------------
# _parse_story
# ---------------------------------------------------------------------------

class TestParseStory:
    def test_full_story(self):
        data = {
            "id": 12345, "title": "My Post", "url": "https://example.com",
            "score": 150, "by": "testuser", "descendants": 42,
            "time": 1700000000, "type": "story"
        }
        story = _parse_story(data, rank=3)
        assert story.rank == 3
        assert story.id == 12345
        assert story.title == "My Post"
        assert story.url == "https://example.com"
        assert story.score == 150
        assert story.by == "testuser"
        assert story.descendants == 42
        assert story.time == 1700000000
        assert story.type == "story"

    def test_missing_fields_use_defaults(self):
        story = _parse_story({}, rank=1)
        assert story.id == 0
        assert story.title == ""
        assert story.url is None
        assert story.score == 0
        assert story.by == ""
        assert story.descendants == 0
        assert story.time == 0

    def test_ask_hn_no_url(self):
        data = {"id": 99, "title": "Ask HN: question", "type": "story"}
        story = _parse_story(data, rank=5)
        assert story.url is None
        assert story.title == "Ask HN: question"


# ---------------------------------------------------------------------------
# fetch_top_stories
# ---------------------------------------------------------------------------

class TestFetchTopStories:
    def _make_urlopen(self, top_ids, stories):
        """Build a mock urlopen that returns top_ids first, then story dicts."""
        call_count = [0]
        responses = [json.dumps(top_ids).encode()] + [
            json.dumps(s).encode() for s in stories
        ]

        def side_effect(url, timeout=10):
            idx = call_count[0]
            call_count[0] += 1
            mock_resp = MagicMock()
            mock_resp.read.return_value = responses[idx]
            mock_resp.__enter__ = lambda s: s
            mock_resp.__exit__ = MagicMock(return_value=False)
            return mock_resp

        return side_effect

    def test_returns_stories(self):
        top_ids = [1, 2]
        story_data = [
            {"id": 1, "title": "Story 1", "score": 100, "by": "u1",
             "descendants": 5, "time": 1, "type": "story"},
            {"id": 2, "title": "Story 2", "score": 200, "by": "u2",
             "descendants": 10, "time": 2, "type": "story"},
        ]
        with patch("urllib.request.urlopen",
                   side_effect=self._make_urlopen(top_ids, story_data)):
            result = fetch_top_stories(limit=2)

        assert len(result) == 2
        assert result[0].rank == 1
        assert result[1].rank == 2

    def test_skips_non_stories(self):
        top_ids = [1, 2]
        story_data = [
            {"id": 1, "title": "Story 1", "score": 100, "by": "u1",
             "descendants": 5, "time": 1, "type": "story"},
            {"id": 2, "title": "Job Post", "score": 0, "by": "company",
             "descendants": 0, "time": 2, "type": "job"},
        ]
        with patch("urllib.request.urlopen",
                   side_effect=self._make_urlopen(top_ids, story_data)):
            result = fetch_top_stories(limit=2)

        assert len(result) == 1
        assert result[0].title == "Story 1"

    def test_skips_none_response(self):
        top_ids = [1]
        with patch("urllib.request.urlopen",
                   side_effect=self._make_urlopen(top_ids, [None])):
            result = fetch_top_stories(limit=1)

        assert result == []

    def test_limit_applied(self):
        top_ids = [1, 2, 3, 4, 5]
        story_data = [
            {"id": i, "title": f"Story {i}", "score": 10, "by": "u",
             "descendants": 0, "time": i, "type": "story"}
            for i in [1, 2]
        ]
        with patch("urllib.request.urlopen",
                   side_effect=self._make_urlopen(top_ids[:2], story_data)):
            result = fetch_top_stories(limit=2)

        assert len(result) == 2


# ---------------------------------------------------------------------------
# TrendingRepo dataclass
# ---------------------------------------------------------------------------

class TestTrendingRepo:
    def test_defaults(self):
        repo = TrendingRepo(
            rank=1, owner="torvalds", name="linux",
            full_name="torvalds/linux", description="Linux kernel",
            language="C", stars_today=50, total_stars=150000, forks=45000,
            url="https://github.com/torvalds/linux"
        )
        assert repo.rank == 1
        assert repo.fetched_date  # auto-populated


# ---------------------------------------------------------------------------
# _parse_int
# ---------------------------------------------------------------------------

class TestParseInt:
    def test_plain_int(self):
        assert _parse_int("1234") == 1234

    def test_comma_separated(self):
        assert _parse_int("1,234") == 1234

    def test_with_whitespace(self):
        assert _parse_int("  567  ") == 567

    def test_invalid_returns_zero(self):
        assert _parse_int("not_a_number") == 0

    def test_empty_string(self):
        assert _parse_int("") == 0


# ---------------------------------------------------------------------------
# _parse_trending
# ---------------------------------------------------------------------------

SAMPLE_HTML = """
<html><body>
<article class="Box-row">
  <h2><a href="/torvalds/linux"> torvalds / linux </a></h2>
  <p>Linux kernel source tree</p>
  <span itemprop="programmingLanguage">C</span>
  <a href="/torvalds/linux/stargazers">152,000</a>
  <a href="/torvalds/linux/forks">46,000</a>
  <span class="d-inline-block float-sm-right">50 stars today</span>
</article>
<article class="Box-row">
  <h2><a href="/python/cpython"> python / cpython </a></h2>
  <p>The Python programming language</p>
  <span itemprop="programmingLanguage">Python</span>
  <a href="/python/cpython/stargazers">60,000</a>
  <a href="/python/cpython/forks">25,000</a>
  <span class="d-inline-block float-sm-right">30 stars today</span>
</article>
</body></html>
"""

MINIMAL_HTML = """
<html><body>
<article class="Box-row">
  <h2><a href="/owner/repo"> owner / repo </a></h2>
</article>
</body></html>
"""

NO_ARTICLES_HTML = "<html><body></body></html>"


class TestParseTrending:
    def test_parses_repos(self):
        repos = _parse_trending(SAMPLE_HTML)
        assert len(repos) == 2
        assert repos[0].owner == "torvalds"
        assert repos[0].name == "linux"
        assert repos[0].full_name == "torvalds/linux"
        assert repos[0].description == "Linux kernel source tree"
        assert repos[0].language == "C"
        assert repos[0].total_stars == 152000
        assert repos[0].forks == 46000
        assert repos[0].stars_today == 50
        assert repos[0].url == "https://github.com/torvalds/linux"

    def test_rank_assigned(self):
        repos = _parse_trending(SAMPLE_HTML)
        assert repos[0].rank == 1
        assert repos[1].rank == 2

    def test_limit_applied(self):
        repos = _parse_trending(SAMPLE_HTML, limit=1)
        assert len(repos) == 1
        assert repos[0].owner == "torvalds"

    def test_empty_html_returns_empty(self):
        repos = _parse_trending(NO_ARTICLES_HTML)
        assert repos == []

    def test_minimal_repo_no_description(self):
        repos = _parse_trending(MINIMAL_HTML)
        assert len(repos) == 1
        assert repos[0].description is None
        assert repos[0].language is None
        assert repos[0].total_stars == 0
        assert repos[0].forks == 0
        assert repos[0].stars_today == 0


# ---------------------------------------------------------------------------
# fetch_trending
# ---------------------------------------------------------------------------

class TestFetchTrending:
    def test_calls_requests_get(self):
        mock_resp = MagicMock()
        mock_resp.text = SAMPLE_HTML
        mock_resp.raise_for_status.return_value = None

        with patch("collectors.github.requests.get", return_value=mock_resp) as mock_get:
            result = fetch_trending(since="daily")

        mock_get.assert_called_once()
        assert len(result) == 2

    def test_with_language_filter(self):
        mock_resp = MagicMock()
        mock_resp.text = SAMPLE_HTML
        mock_resp.raise_for_status.return_value = None

        with patch("collectors.github.requests.get", return_value=mock_resp) as mock_get:
            fetch_trending(language="python", since="weekly")

        call_kwargs = mock_get.call_args
        assert "python" in call_kwargs[0][0]

    def test_raises_on_http_error(self):
        import requests as req_lib
        mock_resp = MagicMock()
        mock_resp.raise_for_status.side_effect = req_lib.HTTPError(
            "http://x", 404, "Not Found", {}, None
        )

        with patch("collectors.github.requests.get", return_value=mock_resp):
            with pytest.raises(req_lib.HTTPError):
                fetch_trending()

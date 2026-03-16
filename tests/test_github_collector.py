"""
Tests for collectors/github.py

Covers:
- TrendingRepo dataclass
- _parse_int helper
- _parse_trending with mocked HTML
- fetch_trending with mocked HTTP response
"""

from datetime import date
from unittest.mock import MagicMock, patch

import pytest

from collectors.github import (
    TrendingRepo,
    _parse_int,
    _parse_trending,
    fetch_trending,
)

# ---------------------------------------------------------------------------
# Minimal GitHub Trending HTML fixture
# ---------------------------------------------------------------------------

MINIMAL_HTML = """
<html>
<body>
<article class="Box-row">
  <h2><a href="/owner1/repo1">owner1 / repo1</a></h2>
  <p>A great repository</p>
  <span itemprop="programmingLanguage">Python</span>
  <a href="/owner1/repo1/stargazers">1,234</a>
  <a href="/owner1/repo1/forks">567</a>
  <span class="d-inline-block float-sm-right">42 stars today</span>
</article>
<article class="Box-row">
  <h2><a href="/owner2/repo2">owner2 / repo2</a></h2>
  <span itemprop="programmingLanguage">JavaScript</span>
  <a href="/owner2/repo2/stargazers">999</a>
  <a href="/owner2/repo2/forks">100</a>
  <span class="d-inline-block float-sm-right">10 star today</span>
</article>
</body>
</html>
"""

EMPTY_HTML = "<html><body></body></html>"

MALFORMED_HEADING_HTML = """
<html>
<body>
<article class="Box-row">
  <h2><a href="/onlyone">onlyone</a></h2>
</article>
</body>
</html>
"""

NO_HEADING_HTML = """
<html>
<body>
<article class="Box-row">
  <p>No heading here</p>
</article>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# _parse_int
# ---------------------------------------------------------------------------

class TestParseInt:
    def test_plain_number(self):
        assert _parse_int("42") == 42

    def test_number_with_comma(self):
        assert _parse_int("1,234") == 1234

    def test_number_with_whitespace(self):
        assert _parse_int("  567  ") == 567

    def test_mixed_commas_and_spaces(self):
        assert _parse_int(" 1,000,000 ") == 1000000

    def test_invalid_returns_zero(self):
        assert _parse_int("n/a") == 0

    def test_empty_string_returns_zero(self):
        assert _parse_int("") == 0


# ---------------------------------------------------------------------------
# TrendingRepo dataclass
# ---------------------------------------------------------------------------

class TestTrendingRepo:
    def test_creation(self):
        repo = TrendingRepo(
            rank=1,
            owner="octocat",
            name="hello-world",
            full_name="octocat/hello-world",
            description="My first repo",
            language="Python",
            stars_today=10,
            total_stars=100,
            forks=5,
            url="https://github.com/octocat/hello-world",
        )
        assert repo.rank == 1
        assert repo.full_name == "octocat/hello-world"
        assert repo.fetched_date == date.today().isoformat()

    def test_no_description(self):
        repo = TrendingRepo(
            rank=1,
            owner="x",
            name="y",
            full_name="x/y",
            description=None,
            language=None,
            stars_today=0,
            total_stars=0,
            forks=0,
            url="https://github.com/x/y",
        )
        assert repo.description is None
        assert repo.language is None


# ---------------------------------------------------------------------------
# _parse_trending
# ---------------------------------------------------------------------------

class TestParseTrending:
    def test_parses_two_repos(self):
        repos = _parse_trending(MINIMAL_HTML, limit=25)
        assert len(repos) == 2

    def test_first_repo_fields(self):
        repos = _parse_trending(MINIMAL_HTML)
        r = repos[0]
        assert r.rank == 1
        assert r.owner == "owner1"
        assert r.name == "repo1"
        assert r.full_name == "owner1/repo1"
        assert r.description == "A great repository"
        assert r.language == "Python"
        assert r.total_stars == 1234
        assert r.forks == 567
        assert r.stars_today == 42
        assert r.url == "https://github.com/owner1/repo1"

    def test_second_repo_no_description(self):
        repos = _parse_trending(MINIMAL_HTML)
        r = repos[1]
        assert r.description is None

    def test_limit_respected(self):
        repos = _parse_trending(MINIMAL_HTML, limit=1)
        assert len(repos) == 1
        assert repos[0].rank == 1

    def test_empty_html_returns_empty(self):
        repos = _parse_trending(EMPTY_HTML)
        assert repos == []

    def test_skips_article_without_heading(self):
        repos = _parse_trending(NO_HEADING_HTML)
        assert repos == []

    def test_skips_article_with_single_part_name(self):
        repos = _parse_trending(MALFORMED_HEADING_HTML)
        assert repos == []

    def test_no_stars_today_defaults_zero(self):
        html = """
        <html><body>
        <article class="Box-row">
          <h2><a href="/a/b">a / b</a></h2>
          <a href="/a/b/stargazers">100</a>
          <a href="/a/b/forks">10</a>
        </article>
        </body></html>
        """
        repos = _parse_trending(html)
        assert repos[0].stars_today == 0


# ---------------------------------------------------------------------------
# fetch_trending (mocked HTTP)
# ---------------------------------------------------------------------------

class TestFetchTrending:
    def test_fetch_calls_requests_get(self):
        mock_response = MagicMock()
        mock_response.text = MINIMAL_HTML
        mock_response.raise_for_status = MagicMock()

        with patch("collectors.github.requests.get", return_value=mock_response) as mock_get:
            repos = fetch_trending(limit=25)

        mock_get.assert_called_once()
        assert len(repos) == 2

    def test_fetch_with_language_filter(self):
        mock_response = MagicMock()
        mock_response.text = MINIMAL_HTML
        mock_response.raise_for_status = MagicMock()

        with patch("collectors.github.requests.get", return_value=mock_response) as mock_get:
            repos = fetch_trending(language="python", limit=25)

        call_args = mock_get.call_args
        assert "python" in call_args[0][0]

    def test_fetch_respects_limit(self):
        mock_response = MagicMock()
        mock_response.text = MINIMAL_HTML
        mock_response.raise_for_status = MagicMock()

        with patch("collectors.github.requests.get", return_value=mock_response):
            repos = fetch_trending(limit=1)

        assert len(repos) == 1

    def test_fetch_raises_on_http_error(self):
        import requests as req

        mock_response = MagicMock()
        mock_response.raise_for_status.side_effect = req.HTTPError("404")

        with patch("collectors.github.requests.get", return_value=mock_response):
            with pytest.raises(req.HTTPError):
                fetch_trending()

    def test_fetch_default_since_parameter(self):
        mock_response = MagicMock()
        mock_response.text = EMPTY_HTML
        mock_response.raise_for_status = MagicMock()

        with patch("collectors.github.requests.get", return_value=mock_response) as mock_get:
            fetch_trending(since="weekly")

        call_kwargs = mock_get.call_args[1]
        assert call_kwargs.get("params", {}).get("since") == "weekly"

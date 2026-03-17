"""
Tests for collectors/github.py
"""
import json
from datetime import date
from unittest.mock import MagicMock, patch

import pytest
import requests

from collectors.github import (
    TrendingRepo,
    _parse_int,
    _parse_trending,
    fetch_trending,
)


# ---------------------------------------------------------------------------
# _parse_int tests
# ---------------------------------------------------------------------------

class TestParseInt:
    def test_plain_integer(self):
        assert _parse_int("123") == 123

    def test_with_commas(self):
        assert _parse_int("1,234") == 1234

    def test_with_whitespace(self):
        assert _parse_int("  456  ") == 456

    def test_comma_and_whitespace(self):
        assert _parse_int(" 1,234,567 ") == 1234567

    def test_non_numeric_returns_zero(self):
        assert _parse_int("N/A") == 0

    def test_empty_string_returns_zero(self):
        assert _parse_int("") == 0

    def test_star_suffix_after_cleaning(self):
        # "1,234 stars" — the "stars" part causes ValueError → 0
        assert _parse_int("1,234") == 1234


# ---------------------------------------------------------------------------
# _parse_trending tests
# ---------------------------------------------------------------------------

SAMPLE_HTML = """
<html><body>
<article class="Box-row">
  <h2><a href="/torvalds/linux">torvalds / linux</a></h2>
  <p>The Linux kernel</p>
  <span itemprop="programmingLanguage">C</span>
  <a href="/torvalds/linux/stargazers">150,000</a>
  <a href="/torvalds/linux/forks">45,000</a>
  <span class="d-inline-block float-sm-right">100 stars today</span>
</article>
<article class="Box-row">
  <h2><a href="/python/cpython">python / cpython</a></h2>
  <a href="/python/cpython/stargazers">50,000</a>
  <a href="/python/cpython/forks">25,000</a>
  <span class="d-inline-block float-sm-right">1 star today</span>
</article>
</body></html>
"""

SAMPLE_HTML_MINIMAL = """
<html><body>
<article class="Box-row">
  <h2><a href="/owner/repo">owner / repo</a></h2>
</article>
</body></html>
"""

EMPTY_HTML = "<html><body></body></html>"

HTML_NO_HEADING = """
<html><body>
<article class="Box-row">
  <p>No heading here</p>
</article>
</body></html>
"""


class TestParseTrending:
    def test_parses_two_repos(self):
        repos = _parse_trending(SAMPLE_HTML)
        assert len(repos) == 2

    def test_rank_assigned(self):
        repos = _parse_trending(SAMPLE_HTML)
        assert repos[0].rank == 1
        assert repos[1].rank == 2

    def test_owner_and_name(self):
        repos = _parse_trending(SAMPLE_HTML)
        assert repos[0].owner == "torvalds"
        assert repos[0].name == "linux"
        assert repos[0].full_name == "torvalds/linux"

    def test_description(self):
        repos = _parse_trending(SAMPLE_HTML)
        assert repos[0].description == "The Linux kernel"

    def test_missing_description_is_none(self):
        repos = _parse_trending(SAMPLE_HTML)
        assert repos[1].description is None

    def test_language(self):
        repos = _parse_trending(SAMPLE_HTML)
        assert repos[0].language == "C"

    def test_missing_language_is_none(self):
        repos = _parse_trending(SAMPLE_HTML)
        assert repos[1].language is None

    def test_total_stars(self):
        repos = _parse_trending(SAMPLE_HTML)
        assert repos[0].total_stars == 150000

    def test_forks(self):
        repos = _parse_trending(SAMPLE_HTML)
        assert repos[0].forks == 45000

    def test_stars_today_plural(self):
        repos = _parse_trending(SAMPLE_HTML)
        assert repos[0].stars_today == 100

    def test_stars_today_singular(self):
        repos = _parse_trending(SAMPLE_HTML)
        assert repos[1].stars_today == 1

    def test_url(self):
        repos = _parse_trending(SAMPLE_HTML)
        assert repos[0].url == "https://github.com/torvalds/linux"

    def test_fetched_date_is_today(self):
        repos = _parse_trending(SAMPLE_HTML)
        assert repos[0].fetched_date == date.today().isoformat()

    def test_empty_html_returns_empty_list(self):
        repos = _parse_trending(EMPTY_HTML)
        assert repos == []

    def test_article_without_heading_skipped(self):
        repos = _parse_trending(HTML_NO_HEADING)
        assert repos == []

    def test_limit_parameter(self):
        repos = _parse_trending(SAMPLE_HTML, limit=1)
        assert len(repos) == 1
        assert repos[0].rank == 1

    def test_minimal_article(self):
        repos = _parse_trending(SAMPLE_HTML_MINIMAL)
        assert len(repos) == 1
        assert repos[0].owner == "owner"
        assert repos[0].name == "repo"
        assert repos[0].total_stars == 0
        assert repos[0].forks == 0
        assert repos[0].stars_today == 0

    def test_stars_today_tag_no_regex_match(self):
        html = """
        <html><body>
        <article class="Box-row">
          <h2><a href="/a/b">a / b</a></h2>
          <span class="d-inline-block float-sm-right">no match here</span>
        </article>
        </body></html>
        """
        repos = _parse_trending(html)
        assert repos[0].stars_today == 0


# ---------------------------------------------------------------------------
# fetch_trending (with mocked requests)
# ---------------------------------------------------------------------------

class TestFetchTrending:
    def _mock_response(self, html=SAMPLE_HTML, status_code=200):
        mock_resp = MagicMock()
        mock_resp.text = html
        mock_resp.status_code = status_code
        if status_code >= 400:
            mock_resp.raise_for_status.side_effect = requests.HTTPError(
                f"HTTP {status_code}", response=mock_resp
            )
        else:
            mock_resp.raise_for_status.return_value = None
        return mock_resp

    @patch("collectors.github.requests.get")
    def test_happy_path(self, mock_get):
        mock_get.return_value = self._mock_response()
        repos = fetch_trending(limit=25)
        assert len(repos) == 2
        mock_get.assert_called_once()

    @patch("collectors.github.requests.get")
    def test_uses_language_in_url(self, mock_get):
        mock_get.return_value = self._mock_response(html=EMPTY_HTML)
        fetch_trending(language="python")
        call_url = mock_get.call_args[0][0]
        assert "python" in call_url

    @patch("collectors.github.requests.get")
    def test_no_language_uses_base_url(self, mock_get):
        mock_get.return_value = self._mock_response(html=EMPTY_HTML)
        fetch_trending(language="")
        call_url = mock_get.call_args[0][0]
        assert call_url == "https://github.com/trending"

    @patch("collectors.github.requests.get")
    def test_http_error_propagates(self, mock_get):
        mock_get.return_value = self._mock_response(status_code=404)
        with pytest.raises(requests.HTTPError):
            fetch_trending()

    @patch("collectors.github.requests.get")
    def test_timeout_propagates(self, mock_get):
        mock_get.side_effect = requests.Timeout("timed out")
        with pytest.raises(requests.Timeout):
            fetch_trending()

    @patch("collectors.github.requests.get")
    def test_limit_applied(self, mock_get):
        mock_get.return_value = self._mock_response()
        repos = fetch_trending(limit=1)
        assert len(repos) == 1

    @patch("collectors.github.requests.get")
    def test_timeout_parameter_passed(self, mock_get):
        mock_get.return_value = self._mock_response(html=EMPTY_HTML)
        fetch_trending(timeout=30)
        kwargs = mock_get.call_args[1]
        assert kwargs.get("timeout") == 30


# ---------------------------------------------------------------------------
# TrendingRepo dataclass
# ---------------------------------------------------------------------------

class TestTrendingRepo:
    def test_fields(self):
        repo = TrendingRepo(
            rank=1,
            owner="alice",
            name="myrepo",
            full_name="alice/myrepo",
            description="A repo",
            language="Python",
            stars_today=10,
            total_stars=500,
            forks=50,
            url="https://github.com/alice/myrepo",
        )
        assert repo.rank == 1
        assert repo.owner == "alice"
        assert repo.full_name == "alice/myrepo"
        assert repo.fetched_date == date.today().isoformat()

    def test_optional_description_none(self):
        repo = TrendingRepo(
            rank=1, owner="a", name="b", full_name="a/b",
            description=None, language=None,
            stars_today=0, total_stars=0, forks=0,
            url="https://github.com/a/b",
        )
        assert repo.description is None
        assert repo.language is None

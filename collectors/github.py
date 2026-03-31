"""
GitHub Trending Repos Collector

Fetches daily trending repositories from GitHub Trending via web scraping.
"""

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Optional

import requests
from bs4 import BeautifulSoup

from collectors.base import BaseCollector, FetchError, ParseError

TRENDING_URL = "https://github.com/trending"


@dataclass
class TrendingRepo:
    rank: int
    owner: str
    name: str
    full_name: str
    description: Optional[str]
    language: Optional[str]
    stars_today: int
    total_stars: int
    forks: int
    url: str
    fetched_date: str = field(default_factory=lambda: date.today().isoformat())


def fetch_trending(
    language: str = "",
    since: str = "daily",
    limit: int = 25,
    timeout: int = 15,
) -> list[TrendingRepo]:
    """
    Fetch trending repositories from GitHub Trending.

    Args:
        language: Filter by programming language (e.g. "python"). Empty string = all languages.
        since: Time range — "daily", "weekly", or "monthly".
        limit: Maximum number of repos to return (max 25 per page).
        timeout: HTTP request timeout in seconds.

    Returns:
        List of TrendingRepo dataclasses ordered by rank (1 = most trending).
    """
    params: dict[str, str] = {"since": since}
    if language:
        params["l"] = language

    url = f"{TRENDING_URL}/{language}" if language else TRENDING_URL

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (compatible; information-bot/1.0; "
            "+https://github.com/rajjagirdar-root/information-bot)"
        ),
        "Accept-Language": "en-US,en;q=0.9",
    }

    response = requests.get(url, params={"since": since}, headers=headers, timeout=timeout)
    response.raise_for_status()

    return _parse_trending(response.text, limit=limit)


def _parse_int(text: str) -> int:
    """Strip commas and whitespace, return int (0 on failure)."""
    cleaned = re.sub(r"[,\s]", "", text.strip())
    try:
        return int(cleaned)
    except ValueError:
        return 0


def _parse_trending(html: str, limit: int = 25) -> list[TrendingRepo]:
    soup = BeautifulSoup(html, "html.parser")
    articles = soup.select("article.Box-row")
    repos: list[TrendingRepo] = []

    for rank, article in enumerate(articles[:limit], start=1):
        # Full name: "owner / repo"
        heading = article.select_one("h2 a")
        if not heading:
            continue

        parts = [p.strip() for p in heading.get_text(separator="/").split("/") if p.strip()]
        if len(parts) < 2:
            continue
        owner, name = parts[0], parts[1]
        full_name = f"{owner}/{name}"
        repo_url = f"https://github.com/{full_name}"

        # Description
        desc_tag = article.select_one("p")
        description = desc_tag.get_text(strip=True) if desc_tag else None

        # Language
        lang_tag = article.select_one("[itemprop='programmingLanguage']")
        language = lang_tag.get_text(strip=True) if lang_tag else None

        # Stars (total)
        star_link = article.select_one("a[href$='/stargazers']")
        total_stars = _parse_int(star_link.get_text()) if star_link else 0

        # Forks
        fork_link = article.select_one("a[href$='/forks']")
        forks = _parse_int(fork_link.get_text()) if fork_link else 0

        # Stars today
        stars_today_tag = article.select_one("span.d-inline-block.float-sm-right")
        stars_today = 0
        if stars_today_tag:
            match = re.search(r"([\d,]+)\s+stars?\s+today", stars_today_tag.get_text())
            if match:
                stars_today = _parse_int(match.group(1))

        repos.append(
            TrendingRepo(
                rank=rank,
                owner=owner,
                name=name,
                full_name=full_name,
                description=description,
                language=language,
                stars_today=stars_today,
                total_stars=total_stars,
                forks=forks,
                url=repo_url,
            )
        )

    return repos


class GitHubCollector(BaseCollector):
    """
    Collector for GitHub Trending repositories.

    Extends BaseCollector so it can be scheduled and dispatched by BotScheduler.

    Usage:
        collector = GitHubCollector()
        result = collector.run()
    """

    def __init__(
        self,
        language: str = "",
        since: str = "daily",
        limit: int = 25,
        timeout: int = 15,
        name: Optional[str] = None,
        metadata: Optional[dict] = None,
    ):
        super().__init__(name=name or "GitHubCollector", timeout=timeout, metadata=metadata)
        self.language = language
        self.since = since
        self.limit = limit

    def fetch(self) -> Any:
        params: dict[str, str] = {"since": self.since}
        url = f"{TRENDING_URL}/{self.language}" if self.language else TRENDING_URL
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (compatible; information-bot/1.0; "
                "+https://github.com/rajjagirdar-root/information-bot)"
            ),
            "Accept-Language": "en-US,en;q=0.9",
        }
        try:
            response = requests.get(
                url, params={"since": self.since}, headers=headers, timeout=self.timeout
            )
            response.raise_for_status()
            return response.text
        except requests.RequestException as exc:
            raise FetchError(f"Failed to fetch GitHub trending: {exc}") from exc

    def parse(self, raw_data: Any) -> list[dict]:
        try:
            repos = _parse_trending(raw_data, limit=self.limit)
            return [
                {
                    "rank": r.rank,
                    "owner": r.owner,
                    "name": r.name,
                    "full_name": r.full_name,
                    "description": r.description,
                    "language": r.language,
                    "stars_today": r.stars_today,
                    "total_stars": r.total_stars,
                    "forks": r.forks,
                    "url": r.url,
                    "fetched_date": r.fetched_date,
                }
                for r in repos
            ]
        except Exception as exc:
            raise ParseError(f"Failed to parse GitHub trending HTML: {exc}") from exc


if __name__ == "__main__":
    import json

    repos = fetch_trending(since="daily")
    print(json.dumps(
        [
            {
                "rank": r.rank,
                "full_name": r.full_name,
                "description": r.description,
                "language": r.language,
                "stars_today": r.stars_today,
                "total_stars": r.total_stars,
                "forks": r.forks,
                "url": r.url,
                "fetched_date": r.fetched_date,
            }
            for r in repos
        ],
        indent=2,
    ))

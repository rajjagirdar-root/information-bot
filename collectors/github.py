"""
GitHub Trending Repos Collector

Fetches daily trending repositories from GitHub Trending via web scraping.
Production-ready with retry logic, error handling, and rate limit management.
"""

import logging
import re
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Optional

import requests
from bs4 import BeautifulSoup

from .base import BaseCollector, CollectionResult
from .utils import (
    NetworkError,
    ParsingError,
    RateLimitError,
    check_rate_limit,
    create_session,
    log_collection_end,
    log_collection_start,
    retry_on_exception,
    safe_get_text,
)

logger = logging.getLogger(__name__)

TRENDING_URL = "https://github.com/trending"
DEFAULT_TIMEOUT = 15
DEFAULT_MAX_RETRIES = 3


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
    
    def to_dict(self) -> dict:
        """Convert to dictionary for JSON serialization."""
        return asdict(self)


class GitHubTrendingCollector(BaseCollector):
    """
    Production-ready GitHub Trending collector.
    
    Features:
    - Automatic retry logic with exponential backoff
    - Rate limit detection and handling
    - Comprehensive error handling for network and parsing issues
    - Configurable timeout and retry settings
    - Structured logging
    """
    
    def __init__(
        self,
        timeout: int = DEFAULT_TIMEOUT,
        max_retries: int = DEFAULT_MAX_RETRIES,
    ):
        """
        Initialize the collector.
        
        Args:
            timeout: HTTP request timeout in seconds
            max_retries: Maximum number of retry attempts
        """
        self.timeout = timeout
        self.max_retries = max_retries
        self.session = create_session(max_retries=max_retries)
    
    @property
    def name(self) -> str:
        return "github_trending"
    
    def collect(
        self,
        language: str = "",
        since: str = "daily",
        limit: int = 25,
    ) -> CollectionResult:
        """
        Collect trending repositories from GitHub.
        
        Args:
            language: Filter by programming language (e.g. "python"). Empty = all languages.
            since: Time range — "daily", "weekly", or "monthly".
            limit: Maximum number of repos to return (max 25 per page).
            
        Returns:
            CollectionResult with success status, data, and optional error
        """
        log_collection_start(
            self.name,
            language=language or "all",
            since=since,
            limit=limit
        )
        
        try:
            repos = self._fetch_trending(language=language, since=since, limit=limit)
            data = [repo.to_dict() for repo in repos]
            
            log_collection_end(self.name, success=True, count=len(data))
            
            return CollectionResult(
                success=True,
                data=data,
                metadata={
                    "language": language or "all",
                    "since": since,
                    "limit": limit,
                    "actual_count": len(data),
                }
            )
        
        except RateLimitError as e:
            error_msg = f"Rate limit exceeded: {e}"
            logger.error(error_msg)
            log_collection_end(self.name, success=False, count=0, error=error_msg)
            return CollectionResult(success=False, data=[], error=error_msg)
        
        except NetworkError as e:
            error_msg = f"Network error: {e}"
            logger.error(error_msg)
            log_collection_end(self.name, success=False, count=0, error=error_msg)
            return CollectionResult(success=False, data=[], error=error_msg)
        
        except ParsingError as e:
            error_msg = f"Parsing error: {e}"
            logger.error(error_msg)
            log_collection_end(self.name, success=False, count=0, error=error_msg)
            return CollectionResult(success=False, data=[], error=error_msg)
        
        except Exception as e:
            error_msg = f"Unexpected error: {e}"
            logger.exception(error_msg)
            log_collection_end(self.name, success=False, count=0, error=error_msg)
            return CollectionResult(success=False, data=[], error=error_msg)
    
    @retry_on_exception(
        max_attempts=DEFAULT_MAX_RETRIES,
        delay=1.0,
        backoff=2.0,
        exceptions=(requests.RequestException, NetworkError),
        logger_func=logger.warning,
    )
    def _fetch_trending(
        self,
        language: str = "",
        since: str = "daily",
        limit: int = 25,
    ) -> list[TrendingRepo]:
        """
        Fetch trending repositories with retry logic.
        
        Args:
            language: Filter by programming language
            since: Time range for trending
            limit: Maximum number of repos
            
        Returns:
            List of TrendingRepo objects
            
        Raises:
            NetworkError: If request fails
            RateLimitError: If rate limit is hit
            ParsingError: If HTML parsing fails
        """
        url = f"{TRENDING_URL}/{language}" if language else TRENDING_URL
        params = {"since": since}
        
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (compatible; information-bot/1.0; "
                "+https://github.com/rajjagirdar-root/information-bot)"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            "Accept-Encoding": "gzip, deflate, br",
            "DNT": "1",
            "Connection": "keep-alive",
            "Upgrade-Insecure-Requests": "1",
        }
        
        try:
            response = self.session.get(
                url,
                params=params,
                headers=headers,
                timeout=self.timeout
            )
            
            # Check for rate limiting
            check_rate_limit(response)
            
            # Raise for other HTTP errors
            response.raise_for_status()
            
        except requests.Timeout as e:
            raise NetworkError(f"Request timeout after {self.timeout}s: {e}")
        except requests.ConnectionError as e:
            raise NetworkError(f"Connection error: {e}")
        except requests.HTTPError as e:
            if response.status_code == 404:
                raise NetworkError(f"GitHub trending page not found (404): {url}")
            raise NetworkError(f"HTTP error {response.status_code}: {e}")
        except requests.RequestException as e:
            raise NetworkError(f"Request failed: {e}")
        
        # Parse the response
        try:
            return self._parse_trending(response.text, limit=limit)
        except Exception as e:
            raise ParsingError(f"Failed to parse trending page: {e}")
    
    def _parse_trending(self, html: str, limit: int = 25) -> list[TrendingRepo]:
        """
        Parse GitHub trending HTML page.
        
        Args:
            html: HTML content to parse
            limit: Maximum number of repos to extract
            
        Returns:
            List of TrendingRepo objects
            
        Raises:
            ParsingError: If parsing fails
        """
        try:
            soup = BeautifulSoup(html, "html.parser")
        except Exception as e:
            raise ParsingError(f"Failed to create BeautifulSoup object: {e}")
        
        articles = soup.select("article.Box-row")
        
        if not articles:
            logger.warning("No trending repositories found on page")
            return []
        
        repos: list[TrendingRepo] = []
        
        for rank, article in enumerate(articles[:limit], start=1):
            try:
                repo = self._parse_repo_article(article, rank)
                if repo:
                    repos.append(repo)
            except Exception as e:
                logger.warning(f"Failed to parse repo at rank {rank}: {e}")
                # Continue parsing other repos instead of failing completely
                continue
        
        if not repos and articles:
            raise ParsingError(
                "Found article elements but failed to parse any repositories. "
                "GitHub may have changed their HTML structure."
            )
        
        return repos
    
    def _parse_repo_article(
        self,
        article: BeautifulSoup,
        rank: int
    ) -> Optional[TrendingRepo]:
        """
        Parse a single repository article element.
        
        Args:
            article: BeautifulSoup article element
            rank: Repository rank
            
        Returns:
            TrendingRepo object or None if parsing fails
        """
        # Full name: "owner / repo"
        heading = article.select_one("h2 a")
        if not heading:
            logger.debug(f"Rank {rank}: No heading found")
            return None
        
        # Extract owner and repo name
        parts = [p.strip() for p in heading.get_text(separator="/").split("/") if p.strip()]
        if len(parts) < 2:
            logger.debug(f"Rank {rank}: Invalid repo name format: {parts}")
            return None
        
        owner, name = parts[0], parts[1]
        full_name = f"{owner}/{name}"
        repo_url = f"https://github.com/{full_name}"
        
        # Description (optional)
        desc_tag = article.select_one("p")
        description = safe_get_text(desc_tag) if desc_tag else None
        
        # Language (optional)
        lang_tag = article.select_one("[itemprop='programmingLanguage']")
        language = safe_get_text(lang_tag) if lang_tag else None
        
        # Total stars
        star_link = article.select_one("a[href$='/stargazers']")
        total_stars = self._parse_int(safe_get_text(star_link)) if star_link else 0
        
        # Forks
        fork_link = article.select_one("a[href$='/forks']")
        forks = self._parse_int(safe_get_text(fork_link)) if fork_link else 0
        
        # Stars today
        stars_today = self._parse_stars_today(article)
        
        return TrendingRepo(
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
    
    def _parse_stars_today(self, article: BeautifulSoup) -> int:
        """
        Parse stars today from article element.
        
        Args:
            article: BeautifulSoup article element
            
        Returns:
            Number of stars today (0 if not found)
        """
        # Try multiple selectors as GitHub may change the structure
        selectors = [
            "span.d-inline-block.float-sm-right",
            "span.float-sm-right",
            "span.d-inline-block",
        ]
        
        for selector in selectors:
            stars_today_tag = article.select_one(selector)
            if stars_today_tag:
                text = safe_get_text(stars_today_tag)
                match = re.search(r"([\d,]+)\s+stars?\s+(?:today|this\s+week|this\s+month)", text, re.IGNORECASE)
                if match:
                    return self._parse_int(match.group(1))
        
        return 0
    
    def _parse_int(self, text: str) -> int:
        """
        Strip commas and whitespace, return int (0 on failure).
        
        Args:
            text: String to parse
            
        Returns:
            Parsed integer or 0 on failure
        """
        cleaned = re.sub(r"[,\s]", "", text.strip())
        try:
            return int(cleaned)
        except (ValueError, AttributeError):
            return 0


# Legacy function for backward compatibility
def fetch_trending(
    language: str = "",
    since: str = "daily",
    limit: int = 25,
    timeout: int = 15,
) -> list[TrendingRepo]:
    """
    Legacy function to fetch trending repositories.
    
    DEPRECATED: Use GitHubTrendingCollector.collect() instead.
    
    Args:
        language: Filter by programming language
        since: Time range — "daily", "weekly", or "monthly"
        limit: Maximum number of repos to return
        timeout: HTTP request timeout in seconds
        
    Returns:
        List of TrendingRepo dataclasses ordered by rank
        
    Raises:
        Exception: If collection fails
    """
    collector = GitHubTrendingCollector(timeout=timeout)
    result = collector.collect(language=language, since=since, limit=limit)
    
    if not result.success:
        raise Exception(result.error)
    
    # Convert back to TrendingRepo objects
    return [
        TrendingRepo(
            rank=item['rank'],
            owner=item['owner'],
            name=item['name'],
            full_name=item['full_name'],
            description=item['description'],
            language=item['language'],
            stars_today=item['stars_today'],
            total_stars=item['total_stars'],
            forks=item['forks'],
            url=item['url'],
            fetched_date=item['fetched_date'],
        )
        for item in result.data
    ]


if __name__ == "__main__":
    import json
    
    # Configure logging
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    )
    
    # Use the new collector interface
    collector = GitHubTrendingCollector()
    result = collector.collect(since="daily", limit=25)
    
    if result.success:
        print(json.dumps(result.data, indent=2))
    else:
        print(f"Error: {result.error}", file=__import__('sys').stderr)
        exit(1)

"""
Shared Utilities for Collectors

Provides retry logic, error handling, and common helper functions.
"""

import logging
import time
from functools import wraps
from typing import Any, Callable, Optional, TypeVar

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

logger = logging.getLogger(__name__)

T = TypeVar('T')


class CollectorError(Exception):
    """Base exception for collector errors."""
    pass


class RateLimitError(CollectorError):
    """Raised when rate limit is hit."""
    pass


class ParsingError(CollectorError):
    """Raised when parsing fails."""
    pass


class NetworkError(CollectorError):
    """Raised when network request fails."""
    pass


def create_session(
    max_retries: int = 3,
    backoff_factor: float = 0.5,
    status_forcelist: tuple[int, ...] = (429, 500, 502, 503, 504),
) -> requests.Session:
    """
    Create a requests session with retry logic.
    
    Args:
        max_retries: Maximum number of retry attempts
        backoff_factor: Backoff factor for retries (delay = backoff_factor * (2 ** retry_count))
        status_forcelist: HTTP status codes to retry on
        
    Returns:
        Configured requests.Session
    """
    session = requests.Session()
    
    retry_strategy = Retry(
        total=max_retries,
        backoff_factor=backoff_factor,
        status_forcelist=status_forcelist,
        allowed_methods=["GET", "POST", "PUT", "DELETE", "HEAD", "OPTIONS"],
    )
    
    adapter = HTTPAdapter(max_retries=retry_strategy)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    
    return session


def retry_on_exception(
    max_attempts: int = 3,
    delay: float = 1.0,
    backoff: float = 2.0,
    exceptions: tuple[type[Exception], ...] = (Exception,),
    logger_func: Optional[Callable[[str], None]] = None,
) -> Callable[[Callable[..., T]], Callable[..., T]]:
    """
    Decorator to retry a function on exception.
    
    Args:
        max_attempts: Maximum number of attempts
        delay: Initial delay between retries in seconds
        backoff: Multiplier for delay after each retry
        exceptions: Tuple of exception types to catch
        logger_func: Optional logging function
        
    Returns:
        Decorated function with retry logic
    """
    def decorator(func: Callable[..., T]) -> Callable[..., T]:
        @wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> T:
            current_delay = delay
            last_exception = None
            
            for attempt in range(1, max_attempts + 1):
                try:
                    return func(*args, **kwargs)
                except exceptions as e:
                    last_exception = e
                    if attempt == max_attempts:
                        break
                    
                    if logger_func:
                        logger_func(
                            f"Attempt {attempt}/{max_attempts} failed: {e}. "
                            f"Retrying in {current_delay}s..."
                        )
                    
                    time.sleep(current_delay)
                    current_delay *= backoff
            
            raise last_exception  # type: ignore
        
        return wrapper
    return decorator


def safe_get_text(element: Any, default: str = "") -> str:
    """
    Safely extract text from a BeautifulSoup element.
    
    Args:
        element: BeautifulSoup element or None
        default: Default value if element is None
        
    Returns:
        Stripped text or default value
    """
    if element is None:
        return default
    return element.get_text(strip=True)


def check_rate_limit(response: requests.Response) -> None:
    """
    Check if response indicates rate limiting and raise appropriate error.
    
    Args:
        response: requests.Response object
        
    Raises:
        RateLimitError: If rate limit is detected
    """
    if response.status_code == 429:
        retry_after = response.headers.get('Retry-After', 'unknown')
        raise RateLimitError(
            f"Rate limit exceeded. Retry after: {retry_after} seconds"
        )
    
    # Check for GitHub-specific rate limit headers
    if 'X-RateLimit-Remaining' in response.headers:
        remaining = int(response.headers.get('X-RateLimit-Remaining', 1))
        if remaining == 0:
            reset_time = response.headers.get('X-RateLimit-Reset', 'unknown')
            raise RateLimitError(
                f"GitHub rate limit exceeded. Resets at: {reset_time}"
            )


def log_collection_start(collector_name: str, **params: Any) -> None:
    """Log the start of a collection run."""
    params_str = ", ".join(f"{k}={v}" for k, v in params.items())
    logger.info(f"Starting collection: {collector_name} ({params_str})")


def log_collection_end(
    collector_name: str,
    success: bool,
    count: int,
    error: Optional[str] = None
) -> None:
    """Log the end of a collection run."""
    if success:
        logger.info(f"Collection complete: {collector_name} - {count} items collected")
    else:
        logger.error(f"Collection failed: {collector_name} - {error}")

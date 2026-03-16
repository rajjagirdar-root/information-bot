"""
Shared Utilities for Data Collectors

Production-ready utilities for HTTP requests, error handling, logging, and data serialization.
Designed for use across all collector modules with consistent error handling and retry logic.
"""

import json
import logging
import time
from dataclasses import asdict, is_dataclass
from datetime import date, datetime
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, TypeVar, Union
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import requests
from requests.adapters import HTTPAdapter
from requests.exceptions import (
    ConnectionError,
    HTTPError as RequestsHTTPError,
    RequestException,
    Timeout,
)
from urllib3.util.retry import Retry

# Type variables for generic retry function
T = TypeVar("T")

# Default configuration
DEFAULT_TIMEOUT = 15
DEFAULT_MAX_RETRIES = 3
DEFAULT_BACKOFF_FACTOR = 0.5
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (compatible; information-bot/1.0; "
    "+https://github.com/rajjagirdar-root/information-bot)"
)

# Logger setup
logger = logging.getLogger(__name__)


class CollectorError(Exception):
    """Base exception for collector errors."""

    pass


class HTTPRequestError(CollectorError):
    """Exception raised for HTTP request failures."""

    def __init__(
        self,
        message: str,
        url: str,
        status_code: Optional[int] = None,
        response_text: Optional[str] = None,
    ):
        self.url = url
        self.status_code = status_code
        self.response_text = response_text
        super().__init__(message)


class RetryExhaustedError(CollectorError):
    """Exception raised when all retry attempts are exhausted."""

    pass


class SerializationError(CollectorError):
    """Exception raised for JSON serialization failures."""

    pass


def configure_logging(
    level: int = logging.INFO,
    format_string: Optional[str] = None,
    log_file: Optional[str] = None,
) -> None:
    """
    Configure logging for collectors.

    Args:
        level: Logging level (e.g., logging.INFO, logging.DEBUG).
        format_string: Custom format string. Defaults to timestamp + level + message.
        log_file: Optional file path to write logs. If None, logs to stderr only.
    """
    if format_string is None:
        format_string = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"

    handlers: List[logging.Handler] = [logging.StreamHandler()]
    if log_file:
        handlers.append(logging.FileHandler(log_file))

    logging.basicConfig(level=level, format=format_string, handlers=handlers)


def get_requests_session(
    max_retries: int = DEFAULT_MAX_RETRIES,
    backoff_factor: float = DEFAULT_BACKOFF_FACTOR,
    status_forcelist: Optional[List[int]] = None,
    pool_connections: int = 10,
    pool_maxsize: int = 10,
) -> requests.Session:
    """
    Create a requests Session with retry logic and connection pooling.

    Args:
        max_retries: Maximum number of retry attempts.
        backoff_factor: Backoff factor for exponential retry delay.
            Sleep time = {backoff_factor} * (2 ^ (retry_number - 1)) seconds.
        status_forcelist: HTTP status codes to force a retry. Defaults to [429, 500, 502, 503, 504].
        pool_connections: Number of connection pools to cache.
        pool_maxsize: Maximum number of connections per pool.

    Returns:
        Configured requests.Session instance.
    """
    if status_forcelist is None:
        status_forcelist = [429, 500, 502, 503, 504]

    retry_strategy = Retry(
        total=max_retries,
        backoff_factor=backoff_factor,
        status_forcelist=status_forcelist,
        allowed_methods=["HEAD", "GET", "POST", "PUT", "DELETE", "OPTIONS", "TRACE"],
        raise_on_status=False,
    )

    adapter = HTTPAdapter(
        max_retries=retry_strategy,
        pool_connections=pool_connections,
        pool_maxsize=pool_maxsize,
    )

    session = requests.Session()
    session.mount("http://", adapter)
    session.mount("https://", adapter)

    return session


def http_get(
    url: str,
    params: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: int = DEFAULT_TIMEOUT,
    user_agent: str = DEFAULT_USER_AGENT,
    session: Optional[requests.Session] = None,
    raise_for_status: bool = True,
) -> requests.Response:
    """
    Perform an HTTP GET request with retry logic and error handling.

    Args:
        url: Target URL.
        params: URL query parameters.
        headers: HTTP headers. User-Agent is automatically added if not present.
        timeout: Request timeout in seconds.
        user_agent: User-Agent string. Used if not specified in headers.
        session: Optional requests.Session. If None, creates a new session with retry logic.
        raise_for_status: If True, raises HTTPRequestError on 4xx/5xx status codes.

    Returns:
        requests.Response object.

    Raises:
        HTTPRequestError: On request failure or bad status code.
        RetryExhaustedError: When all retries are exhausted.
    """
    if headers is None:
        headers = {}

    if "User-Agent" not in headers:
        headers["User-Agent"] = user_agent

    if session is None:
        session = get_requests_session()

    try:
        logger.debug(f"GET request to {url} with params={params}")
        response = session.get(url, params=params, headers=headers, timeout=timeout)

        if raise_for_status:
            try:
                response.raise_for_status()
            except RequestsHTTPError as e:
                raise HTTPRequestError(
                    message=f"HTTP {response.status_code} error for URL: {url}",
                    url=url,
                    status_code=response.status_code,
                    response_text=response.text[:500],  # Limit response text
                ) from e

        logger.debug(f"GET request successful: {url} (status={response.status_code})")
        return response

    except Timeout as e:
        logger.error(f"Request timeout for {url} after {timeout}s")
        raise HTTPRequestError(
            message=f"Request timeout after {timeout}s",
            url=url,
        ) from e

    except ConnectionError as e:
        logger.error(f"Connection error for {url}: {e}")
        raise HTTPRequestError(
            message=f"Connection error: {e}",
            url=url,
        ) from e

    except RequestException as e:
        logger.error(f"Request exception for {url}: {e}")
        raise HTTPRequestError(
            message=f"Request failed: {e}",
            url=url,
        ) from e


def http_post(
    url: str,
    data: Optional[Union[Dict[str, Any], str, bytes]] = None,
    json_data: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: int = DEFAULT_TIMEOUT,
    user_agent: str = DEFAULT_USER_AGENT,
    session: Optional[requests.Session] = None,
    raise_for_status: bool = True,
) -> requests.Response:
    """
    Perform an HTTP POST request with retry logic and error handling.

    Args:
        url: Target URL.
        data: Request body data (form data or raw bytes).
        json_data: JSON data to send in request body. Takes precedence over data.
        headers: HTTP headers. User-Agent is automatically added if not present.
        timeout: Request timeout in seconds.
        user_agent: User-Agent string. Used if not specified in headers.
        session: Optional requests.Session. If None, creates a new session with retry logic.
        raise_for_status: If True, raises HTTPRequestError on 4xx/5xx status codes.

    Returns:
        requests.Response object.

    Raises:
        HTTPRequestError: On request failure or bad status code.
        RetryExhaustedError: When all retries are exhausted.
    """
    if headers is None:
        headers = {}

    if "User-Agent" not in headers:
        headers["User-Agent"] = user_agent

    if session is None:
        session = get_requests_session()

    try:
        logger.debug(f"POST request to {url}")
        response = session.post(
            url, data=data, json=json_data, headers=headers, timeout=timeout
        )

        if raise_for_status:
            try:
                response.raise_for_status()
            except RequestsHTTPError as e:
                raise HTTPRequestError(
                    message=f"HTTP {response.status_code} error for URL: {url}",
                    url=url,
                    status_code=response.status_code,
                    response_text=response.text[:500],
                ) from e

        logger.debug(f"POST request successful: {url} (status={response.status_code})")
        return response

    except Timeout as e:
        logger.error(f"Request timeout for {url} after {timeout}s")
        raise HTTPRequestError(
            message=f"Request timeout after {timeout}s",
            url=url,
        ) from e

    except ConnectionError as e:
        logger.error(f"Connection error for {url}: {e}")
        raise HTTPRequestError(
            message=f"Connection error: {e}",
            url=url,
        ) from e

    except RequestException as e:
        logger.error(f"Request exception for {url}: {e}")
        raise HTTPRequestError(
            message=f"Request failed: {e}",
            url=url,
        ) from e


def urllib_get(
    url: str,
    headers: Optional[Dict[str, str]] = None,
    timeout: int = DEFAULT_TIMEOUT,
    user_agent: str = DEFAULT_USER_AGENT,
) -> bytes:
    """
    Perform an HTTP GET request using urllib (no external dependencies).

    Useful for lightweight requests when requests library is not available.
    Does not include automatic retry logic.

    Args:
        url: Target URL.
        headers: HTTP headers. User-Agent is automatically added if not present.
        timeout: Request timeout in seconds.
        user_agent: User-Agent string. Used if not specified in headers.

    Returns:
        Response body as bytes.

    Raises:
        HTTPRequestError: On request failure.
    """
    if headers is None:
        headers = {}

    if "User-Agent" not in headers:
        headers["User-Agent"] = user_agent

    request = Request(url, headers=headers)

    try:
        logger.debug(f"urllib GET request to {url}")
        with urlopen(request, timeout=timeout) as response:
            data = response.read()
            logger.debug(f"urllib GET successful: {url}")
            return data

    except HTTPError as e:
        logger.error(f"HTTP error for {url}: {e.code} {e.reason}")
        raise HTTPRequestError(
            message=f"HTTP {e.code} error: {e.reason}",
            url=url,
            status_code=e.code,
        ) from e

    except URLError as e:
        logger.error(f"URL error for {url}: {e.reason}")
        raise HTTPRequestError(
            message=f"URL error: {e.reason}",
            url=url,
        ) from e

    except Exception as e:
        logger.error(f"Unexpected error for {url}: {e}")
        raise HTTPRequestError(
            message=f"Request failed: {e}",
            url=url,
        ) from e


def retry_with_backoff(
    max_retries: int = DEFAULT_MAX_RETRIES,
    backoff_factor: float = DEFAULT_BACKOFF_FACTOR,
    exceptions: tuple = (Exception,),
    on_retry: Optional[Callable[[Exception, int], None]] = None,
) -> Callable[[Callable[..., T]], Callable[..., T]]:
    """
    Decorator to add retry logic with exponential backoff to any function.

    Args:
        max_retries: Maximum number of retry attempts.
        backoff_factor: Backoff factor for exponential delay.
        exceptions: Tuple of exception types to catch and retry.
        on_retry: Optional callback function(exception, attempt_number) called on each retry.

    Returns:
        Decorator function that wraps the target function with retry logic.

    Raises:
        RetryExhaustedError: When all retries are exhausted.
        
    Example:
        @retry_with_backoff(max_retries=3, backoff_factor=0.5)
        def my_function():
            # function code
            pass
    """

    def decorator(func: Callable[..., T]) -> Callable[..., T]:
        def wrapper(*args: Any, **kwargs: Any) -> T:
            last_exception: Optional[Exception] = None

            for attempt in range(max_retries + 1):
                try:
                    return func(*args, **kwargs)
                except exceptions as e:
                    last_exception = e
                    if attempt == max_retries:
                        logger.error(
                            f"All {max_retries} retry attempts exhausted for {func.__name__}"
                        )
                        raise RetryExhaustedError(
                            f"Failed after {max_retries} retries: {e}"
                        ) from e

                    sleep_time = backoff_factor * (2**attempt)
                    logger.warning(
                        f"Attempt {attempt + 1}/{max_retries + 1} failed for {func.__name__}: {e}. "
                        f"Retrying in {sleep_time:.2f}s..."
                    )

                    if on_retry:
                        on_retry(e, attempt + 1)

                    time.sleep(sleep_time)

            # This should never be reached, but for type safety
            if last_exception:
                raise last_exception
            raise RetryExhaustedError("Retry logic failed unexpectedly")

        return wrapper
    return decorator


def execute_with_retry(
    func: Callable[..., T],
    *args: Any,
    max_retries: int = DEFAULT_MAX_RETRIES,
    backoff_factor: float = DEFAULT_BACKOFF_FACTOR,
    exceptions: tuple = (RequestException, Timeout, ConnectionError),
    **kwargs: Any,
) -> T:
    """
    Execute a function with automatic retry logic and exponential backoff.
    
    This is a convenience function that applies retry logic for direct execution.
    Use this when you want to retry a function call without creating a decorator.
    
    Args:
        func: Function to execute with retry logic.
        *args: Positional arguments to pass to func.
        max_retries: Maximum number of retry attempts.
        backoff_factor: Backoff factor for exponential delay.
        exceptions: Tuple of exception types to catch and retry.
        **kwargs: Keyword arguments to pass to func.
    
    Returns:
        Return value of func.
    
    Raises:
        RetryExhaustedError: When all retries are exhausted.
    
    Example:
        result = execute_with_retry(requests.get, "https://api.example.com", timeout=10)
    """
    last_exception: Optional[Exception] = None

    for attempt in range(max_retries + 1):
        try:
            return func(*args, **kwargs)
        except exceptions as e:
            last_exception = e
            if attempt == max_retries:
                logger.error(
                    f"All {max_retries} retry attempts exhausted for {func.__name__}"
                )
                raise RetryExhaustedError(
                    f"Failed after {max_retries} retries: {e}"
                ) from e

            sleep_time = backoff_factor * (2**attempt)
            logger.warning(
                f"Attempt {attempt + 1}/{max_retries + 1} failed for {func.__name__}: {e}. "
                f"Retrying in {sleep_time:.2f}s..."
            )

            time.sleep(sleep_time)

    # This should never be reached, but for type safety
    if last_exception:
        raise last_exception
    raise RetryExhaustedError("Retry logic failed unexpectedly")


def safe_json_loads(
    data: Union[str, bytes],
    default: Optional[T] = None,
    raise_on_error: bool = False,
) -> Union[Any, T]:
    """
    Safely parse JSON data with error handling.

    Args:
        data: JSON string or bytes to parse.
        default: Default value to return on parse error. Defaults to None.
        raise_on_error: If True, raises SerializationError on parse failure.

    Returns:
        Parsed JSON data, or default value on error.

    Raises:
        SerializationError: If raise_on_error is True and parsing fails.
    """
    try:
        if isinstance(data, bytes):
            data = data.decode("utf-8")
        return json.loads(data)
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        logger.error(f"JSON parse error: {e}")
        if raise_on_error:
            raise SerializationError(f"Failed to parse JSON: {e}") from e
        return default


def safe_json_dumps(
    obj: Any,
    default: Optional[str] = None,
    raise_on_error: bool = False,
    indent: Optional[int] = None,
    ensure_ascii: bool = False,
) -> Optional[str]:
    """
    Safely serialize object to JSON string with error handling.

    Handles common types like dataclasses, datetime, date, Enum automatically.

    Args:
        obj: Object to serialize.
        default: Default value to return on serialization error. Defaults to None.
        raise_on_error: If True, raises SerializationError on failure.
        indent: JSON indentation level for pretty-printing. None = compact.
        ensure_ascii: If True, escapes non-ASCII characters.

    Returns:
        JSON string, or default value on error.

    Raises:
        SerializationError: If raise_on_error is True and serialization fails.
    """

    def json_encoder(obj: Any) -> Any:
        """Custom JSON encoder for non-standard types."""
        if is_dataclass(obj):
            return asdict(obj)
        if isinstance(obj, (datetime, date)):
            return obj.isoformat()
        if isinstance(obj, Enum):
            return obj.value
        # Let json.dumps raise TypeError for unhandled types
        raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")

    try:
        return json.dumps(
            obj, default=json_encoder, indent=indent, ensure_ascii=ensure_ascii
        )
    except (TypeError, ValueError) as e:
        logger.error(f"JSON serialization error: {e}")
        if raise_on_error:
            raise SerializationError(f"Failed to serialize to JSON: {e}") from e
        return default


def generate_idempotency_key(*args: Any, **kwargs: Any) -> str:
    """
    Generate a deterministic idempotency key from function arguments.
    
    This creates a unique hash based on the input arguments to ensure
    that the same inputs always produce the same key, enabling idempotent operations.
    
    Args:
        *args: Positional arguments to hash.
        **kwargs: Keyword arguments to hash.
    
    Returns:
        SHA-256 hash as a hexadecimal string.
    
    Example:
        key = generate_idempotency_key("https://api.example.com", limit=10)
    """
    import hashlib
    
    # Convert args and kwargs to a canonical JSON representation
    data = {
        "args": args,
        "kwargs": sorted(kwargs.items())  # Sort for determinism
    }
    json_str = safe_json_dumps(data, raise_on_error=False, ensure_ascii=True)
    if json_str is None:
        # Fallback to string representation if JSON serialization fails
        json_str = str(data)
    
    # Generate SHA-256 hash
    return hashlib.sha256(json_str.encode('utf-8')).hexdigest()


class IdempotencyCache:
    """
    Simple in-memory cache for idempotent operations.
    
    Prevents duplicate processing of the same request by caching results
    based on idempotency keys. This is useful for preventing duplicate
    writes when retrying failed operations.
    
    Example:
        cache = IdempotencyCache()
        key = generate_idempotency_key(url, params)
        
        if cache.has(key):
            return cache.get(key)
        
        result = fetch_data(url, params)
        cache.set(key, result)
        return result
    """
    
    def __init__(self, max_size: int = 1000):
        """
        Initialize the idempotency cache.
        
        Args:
            max_size: Maximum number of entries to cache (LRU eviction).
        """
        self._cache: Dict[str, Any] = {}
        self._access_order: List[str] = []
        self._max_size = max_size
    
    def has(self, key: str) -> bool:
        """Check if a key exists in the cache."""
        return key in self._cache
    
    def get(self, key: str) -> Optional[Any]:
        """
        Get a value from the cache.
        
        Args:
            key: Idempotency key.
        
        Returns:
            Cached value, or None if not found.
        """
        if key in self._cache:
            # Update access order (move to end for LRU)
            self._access_order.remove(key)
            self._access_order.append(key)
            return self._cache[key]
        return None
    
    def set(self, key: str, value: Any) -> None:
        """
        Set a value in the cache.
        
        Args:
            key: Idempotency key.
            value: Value to cache.
        """
        # Evict oldest entry if cache is full
        if len(self._cache) >= self._max_size and key not in self._cache:
            oldest_key = self._access_order.pop(0)
            del self._cache[oldest_key]
        
        # Add or update entry
        if key in self._cache:
            self._access_order.remove(key)
        self._cache[key] = value
        self._access_order.append(key)
    
    def clear(self) -> None:
        """Clear all entries from the cache."""
        self._cache.clear()
        self._access_order.clear()
    
    def size(self) -> int:
        """Return the current number of cached entries."""
        return len(self._cache)


def log_error(
    message: str,
    error: Optional[Exception] = None,
    context: Optional[Dict[str, Any]] = None,
    level: int = logging.ERROR,
) -> None:
    """
    Log an error with optional exception details and context.

    Args:
        message: Error message.
        error: Optional exception object. If provided, includes traceback.
        context: Optional dictionary of context data to include in log.
        level: Logging level (default: logging.ERROR).
    """
    log_parts = [message]

    if context:
        context_str = ", ".join(f"{k}={v}" for k, v in context.items())
        log_parts.append(f"Context: {context_str}")

    if error:
        log_parts.append(f"Exception: {type(error).__name__}: {error}")

    full_message = " | ".join(log_parts)

    if error:
        logger.log(level, full_message, exc_info=True)
    else:
        logger.log(level, full_message)


def log_info(message: str, context: Optional[Dict[str, Any]] = None) -> None:
    """
    Log an info message with optional context.

    Args:
        message: Info message.
        context: Optional dictionary of context data.
    """
    if context:
        context_str = ", ".join(f"{k}={v}" for k, v in context.items())
        message = f"{message} | Context: {context_str}"
    logger.info(message)


def log_debug(message: str, context: Optional[Dict[str, Any]] = None) -> None:
    """
    Log a debug message with optional context.

    Args:
        message: Debug message.
        context: Optional dictionary of context data.
    """
    if context:
        context_str = ", ".join(f"{k}={v}" for k, v in context.items())
        message = f"{message} | Context: {context_str}"
    logger.debug(message)


def format_user_agent(
    bot_name: str = "information-bot",
    version: str = "1.0",
    url: str = "https://github.com/rajjagirdar-root/information-bot",
    browser: str = "Mozilla/5.0",
) -> str:
    """
    Format a proper User-Agent string.

    Args:
        bot_name: Name of the bot.
        version: Bot version.
        url: Project URL.
        browser: Browser identification string.

    Returns:
        Formatted User-Agent string.
    """
    return f"{browser} (compatible; {bot_name}/{version}; +{url})"


# Convenience function for backward compatibility with existing HN collector
def fetch_json(url: str, timeout: int = DEFAULT_TIMEOUT) -> Any:
    """
    Fetch and parse JSON from a URL using urllib.

    Backward-compatible with existing HN collector code.

    Args:
        url: Target URL.
        timeout: Request timeout in seconds.

    Returns:
        Parsed JSON data.

    Raises:
        HTTPRequestError: On request failure.
        SerializationError: On JSON parse failure.
    """
    data = urllib_get(url, timeout=timeout)
    return safe_json_loads(data, raise_on_error=True)

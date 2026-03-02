# Collectors Utils Usage Guide

## Overview

`collectors/utils.py` provides production-ready utilities for building robust data collectors with:
- HTTP request helpers with automatic retry logic
- Timeout handling and connection pooling
- User-agent management
- Error logging with context
- JSON serialization for complex types (dataclasses, dates, enums)
- Custom exceptions for better error handling

## Quick Start

```python
from collectors.utils import (
    http_get,
    safe_json_loads,
    safe_json_dumps,
    log_error,
    log_info,
    HTTPRequestError,
)

# Make HTTP requests with automatic retries
try:
    response = http_get("https://api.example.com/data", timeout=10)
    data = response.json()
except HTTPRequestError as e:
    log_error("API request failed", error=e, context={"url": e.url})
```

## HTTP Request Helpers

### Using `http_get` (Recommended)

Built-in retry logic, connection pooling, and error handling:

```python
from collectors.utils import http_get, get_requests_session

# Simple GET request
response = http_get(
    "https://github.com/trending",
    params={"since": "daily"},
    timeout=15,
)

# Custom headers
response = http_get(
    "https://api.example.com/v1/data",
    headers={"Authorization": "Bearer token"},
    timeout=20,
)

# Reuse session for multiple requests (connection pooling)
session = get_requests_session(max_retries=5)
response1 = http_get("https://api.example.com/endpoint1", session=session)
response2 = http_get("https://api.example.com/endpoint2", session=session)
```

### Using `http_post`

```python
from collectors.utils import http_post

# POST with JSON data
response = http_post(
    "https://api.example.com/create",
    json_data={"name": "example", "value": 42},
    timeout=15,
)

# POST with form data
response = http_post(
    "https://api.example.com/submit",
    data={"field1": "value1", "field2": "value2"},
)
```

### Using `urllib_get` (No external dependencies)

Lightweight alternative when `requests` library overhead is not needed:

```python
from collectors.utils import urllib_get

data = urllib_get("https://api.example.com/data", timeout=10)
# Returns bytes, decode as needed
text = data.decode("utf-8")
```

### Backward-compatible `fetch_json`

Drop-in replacement for HN collector's `fetch_json`:

```python
from collectors.utils import fetch_json

# Replaces urllib + json.loads pattern
top_stories = fetch_json("https://hacker-news.firebaseio.com/v0/topstories.json")
```

## Retry Logic

### Automatic Retries with HTTP Helpers

All `http_get` and `http_post` calls include automatic retry with exponential backoff:

```python
from collectors.utils import http_get, get_requests_session

# Default: 3 retries, backoff factor 0.5, retries on [429, 500, 502, 503, 504]
response = http_get("https://api.example.com/data")

# Custom retry configuration
session = get_requests_session(
    max_retries=5,
    backoff_factor=1.0,  # Longer delays between retries
    status_forcelist=[429, 500, 502, 503, 504, 408],
)
response = http_get("https://api.example.com/data", session=session)
```

### Manual Retry for Any Function

```python
from collectors.utils import retry_with_backoff

@retry_with_backoff(
    max_retries=3,
    backoff_factor=0.5,
    exceptions=(IOError, ConnectionError),
)
def unstable_operation():
    # Your code here
    pass

# Or wrap existing function
def my_function():
    pass

wrapped = retry_with_backoff(my_function, max_retries=5)
result = wrapped()
```

## JSON Serialization

### Serializing Complex Types

Handles dataclasses, dates, datetimes, and enums automatically:

```python
from dataclasses import dataclass
from datetime import date
from collectors.utils import safe_json_dumps

@dataclass
class TrendingRepo:
    name: str
    stars: int
    fetched_date: date

repo = TrendingRepo(name="example/repo", stars=1000, fetched_date=date.today())

# Automatically serializes dataclass and date
json_str = safe_json_dumps(repo)
# Output: {"name": "example/repo", "stars": 1000, "fetched_date": "2024-01-15"}

# Pretty-printed JSON
json_str = safe_json_dumps(repo, indent=2)
```

### Safe JSON Parsing

```python
from collectors.utils import safe_json_loads

# With error handling - returns default on failure
data = safe_json_loads('{"key": "value"}', default={})

# Raise exception on parse error
data = safe_json_loads('{"key": "value"}', raise_on_error=True)

# Works with bytes
data = safe_json_loads(b'{"key": "value"}')
```

## Error Handling and Logging

### Custom Exceptions

```python
from collectors.utils import HTTPRequestError, SerializationError, CollectorError

try:
    response = http_get("https://api.example.com/data")
except HTTPRequestError as e:
    # Access error details
    print(f"URL: {e.url}")
    print(f"Status: {e.status_code}")
    print(f"Response: {e.response_text}")
```

### Logging Utilities

```python
from collectors.utils import log_info, log_error, log_debug, configure_logging

# Configure logging at startup
configure_logging(level=logging.INFO, log_file="collector.log")

# Log with context
log_info("Starting collection", context={"source": "github", "limit": 25})

# Log errors with exception details
try:
    response = http_get("https://api.example.com/data")
except HTTPRequestError as e:
    log_error(
        "Failed to fetch data",
        error=e,
        context={"url": e.url, "retry_count": 3}
    )

# Debug logging
log_debug("Processing item", context={"item_id": 123, "rank": 1})
```

## Integration Examples

### Updating GitHub Collector

Before:
```python
response = requests.get(url, params={"since": since}, headers=headers, timeout=timeout)
response.raise_for_status()
```

After:
```python
from collectors.utils import http_get, log_error, HTTPRequestError

try:
    response = http_get(url, params={"since": since}, headers=headers, timeout=timeout)
except HTTPRequestError as e:
    log_error("Failed to fetch trending repos", error=e, context={"since": since})
    raise
```

### Updating HN Collector

Before:
```python
def fetch_json(url: str):
    with urllib.request.urlopen(url) as response:
        return json.loads(response.read().decode())
```

After:
```python
from collectors.utils import fetch_json  # Drop-in replacement with better error handling
```

Or with explicit error handling:
```python
from collectors.utils import urllib_get, safe_json_loads, log_error, HTTPRequestError

def fetch_json(url: str):
    try:
        data = urllib_get(url, timeout=15)
        return safe_json_loads(data, raise_on_error=True)
    except HTTPRequestError as e:
        log_error("HN API request failed", error=e, context={"url": url})
        raise
```

### Creating New Collector with Utils

```python
from dataclasses import dataclass
from datetime import date
from typing import List
from collectors.utils import (
    http_get,
    safe_json_dumps,
    log_info,
    log_error,
    HTTPRequestError,
    get_requests_session,
)

@dataclass
class Article:
    title: str
    url: str
    score: int
    fetched_date: date

def collect_articles(limit: int = 10) -> List[Article]:
    """Collect articles with robust error handling."""
    session = get_requests_session(max_retries=3)
    articles = []
    
    try:
        log_info("Starting article collection", context={"limit": limit})
        
        response = http_get(
            "https://api.example.com/articles",
            params={"limit": limit},
            session=session,
            timeout=15,
        )
        
        data = response.json()
        
        for item in data["articles"]:
            article = Article(
                title=item["title"],
                url=item["url"],
                score=item["score"],
                fetched_date=date.today(),
            )
            articles.append(article)
        
        log_info("Collection completed", context={"count": len(articles)})
        return articles
        
    except HTTPRequestError as e:
        log_error(
            "Failed to collect articles",
            error=e,
            context={"url": e.url, "status": e.status_code}
        )
        raise
```

## Configuration

### Session Configuration

```python
from collectors.utils import get_requests_session

# Production settings with aggressive retries
session = get_requests_session(
    max_retries=5,
    backoff_factor=1.0,
    status_forcelist=[408, 429, 500, 502, 503, 504],
    pool_connections=20,  # Increased connection pool
    pool_maxsize=20,
)
```

### Logging Configuration

```python
from collectors.utils import configure_logging
import logging

# Development: verbose logging to console
configure_logging(level=logging.DEBUG)

# Production: info level to file
configure_logging(
    level=logging.INFO,
    log_file="/var/log/collectors/app.log"
)

# Custom format
configure_logging(
    level=logging.INFO,
    format_string="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
```

### User-Agent Configuration

```python
from collectors.utils import format_user_agent, http_get

# Default user agent (already configured)
response = http_get("https://api.example.com/data")

# Custom user agent
custom_ua = format_user_agent(
    bot_name="my-collector",
    version="2.0",
    url="https://github.com/example/my-collector"
)
response = http_get("https://api.example.com/data", user_agent=custom_ua)
```

## Error Handling Patterns

### Graceful Degradation

```python
from collectors.utils import http_get, log_error, HTTPRequestError

def fetch_with_fallback(primary_url: str, fallback_url: str):
    try:
        return http_get(primary_url, timeout=10)
    except HTTPRequestError as e:
        log_error("Primary source failed, trying fallback", error=e)
        try:
            return http_get(fallback_url, timeout=10)
        except HTTPRequestError as e2:
            log_error("Fallback also failed", error=e2)
            raise
```

### Partial Success

```python
from collectors.utils import http_get, log_error, HTTPRequestError

def collect_multiple_sources(urls: List[str]) -> List[dict]:
    results = []
    errors = []
    
    for url in urls:
        try:
            response = http_get(url, timeout=10)
            results.append(response.json())
        except HTTPRequestError as e:
            log_error(f"Failed to fetch {url}", error=e)
            errors.append({"url": url, "error": str(e)})
    
    if not results and errors:
        raise CollectorError(f"All {len(errors)} sources failed")
    
    return results
```

## Best Practices

1. **Always use timeouts**: Prevent indefinite hangs
   ```python
   response = http_get(url, timeout=15)  # ✓ Good
   response = http_get(url)  # ✗ Uses default, but explicit is better
   ```

2. **Reuse sessions for multiple requests**: Better performance
   ```python
   session = get_requests_session()
   for url in urls:
       response = http_get(url, session=session)
   ```

3. **Log errors with context**: Makes debugging easier
   ```python
   log_error("Fetch failed", error=e, context={"url": url, "attempt": 3})
   ```

4. **Use safe JSON functions**: Handle errors gracefully
   ```python
   data = safe_json_loads(response_text, default={})  # ✓ Good
   data = json.loads(response_text)  # ✗ Can crash
   ```

5. **Configure logging early**: At module/app startup
   ```python
   if __name__ == "__main__":
       configure_logging(level=logging.INFO)
       # ... rest of code
   ```

## API Reference

See docstrings in `collectors/utils.py` for complete API documentation:
- All functions include type hints
- Comprehensive parameter documentation
- Exception specifications
- Usage examples in docstrings

# Collectors Module

Production-ready data collectors with standardized interfaces, comprehensive error handling, and retry logic.

## Features

- **Standardized Interface**: All collectors inherit from `BaseCollector` and return `CollectionResult`
- **Retry Logic**: Automatic retry with exponential backoff for network failures
- **Error Handling**: Comprehensive handling of rate limits, timeouts, parsing errors
- **Structured Logging**: Detailed logs for debugging and monitoring
- **Type Safety**: Full type hints for better IDE support

## Quick Start

### Using the GitHub Trending Collector

```python
from collectors import GitHubTrendingCollector

# Initialize collector
collector = GitHubTrendingCollector(timeout=15, max_retries=3)

# Collect trending repos
result = collector.collect(language="python", since="daily", limit=25)

if result.success:
    print(f"Collected {len(result.data)} repos")
    for repo in result.data:
        print(f"{repo['rank']}. {repo['full_name']} - {repo['stars_today']} stars today")
else:
    print(f"Collection failed: {result.error}")
```

### Using the Legacy API (backward compatible)

```python
from collectors import fetch_trending

repos = fetch_trending(language="python", since="daily", limit=25)
for repo in repos:
    print(f"{repo.rank}. {repo.full_name}")
```

## Architecture

### Base Classes

#### `BaseCollector`

Abstract base class that all collectors must inherit from.

**Required Methods:**
- `collect(**kwargs) -> CollectionResult`: Main collection method
- `name -> str`: Property returning collector name

#### `CollectionResult`

Standardized result format for all collectors.

**Fields:**
- `success: bool`: Whether collection succeeded
- `data: list[dict]`: Collected data as list of dictionaries
- `error: Optional[str]`: Error message if failed
- `collected_at: str`: ISO timestamp of collection
- `metadata: dict`: Additional metadata (collector-specific)

### Utilities

The `utils.py` module provides shared functionality:

#### Session Management
```python
from collectors.utils import create_session

# Create session with retry logic
session = create_session(max_retries=3, backoff_factor=0.5)
response = session.get(url)
```

#### Retry Decorator
```python
from collectors.utils import retry_on_exception

@retry_on_exception(max_attempts=3, delay=1.0, backoff=2.0)
def fetch_data():
    # Will retry on failure with exponential backoff
    return requests.get(url)
```

#### Error Types
- `CollectorError`: Base exception for all collector errors
- `RateLimitError`: Raised when rate limit is hit
- `NetworkError`: Raised for network/HTTP failures
- `ParsingError`: Raised when parsing fails

## GitHub Trending Collector

### Configuration

```python
collector = GitHubTrendingCollector(
    timeout=15,        # Request timeout in seconds
    max_retries=3      # Maximum retry attempts
)
```

### Collection Parameters

```python
result = collector.collect(
    language="python",  # Filter by language (empty = all)
    since="daily",      # "daily", "weekly", or "monthly"
    limit=25           # Max repos to return (max 25)
)
```

### Output Format

```json
{
  "success": true,
  "data": [
    {
      "rank": 1,
      "owner": "microsoft",
      "name": "markitdown",
      "full_name": "microsoft/markitdown",
      "description": "Python tool for converting files...",
      "language": "Python",
      "stars_today": 805,
      "total_stars": 89096,
      "forks": 5226,
      "url": "https://github.com/microsoft/markitdown",
      "fetched_date": "2026-03-01"
    }
  ],
  "error": null,
  "collected_at": "2026-03-01T22:45:58.641000",
  "metadata": {
    "language": "python",
    "since": "daily",
    "limit": 25,
    "actual_count": 25
  }
}
```

## Error Handling

The collector handles various error scenarios:

### Rate Limiting
- Detects HTTP 429 and GitHub rate limit headers
- Returns error with retry timing information
- Automatic retry with backoff (configurable)

### Network Errors
- Timeouts
- Connection errors
- DNS failures
- HTTP errors (404, 500, etc.)

### Parsing Errors
- Invalid HTML structure
- Missing elements
- Changed GitHub layout

### Resilient Parsing
- Continues on partial failures
- Logs warnings for individual repo parsing errors
- Returns successfully parsed repos even if some fail

## Testing

Run the comprehensive test suite:

```bash
python test_github_collector.py
```

Tests cover:
- Successful collection
- Timeout handling
- Rate limit handling
- Network error handling
- Parsing error handling
- HTTP 404 handling
- Partial parsing resilience
- Different time ranges
- Language filtering

## Creating New Collectors

To create a new collector:

1. Inherit from `BaseCollector`
2. Implement `collect()` method
3. Implement `name` property
4. Use utilities from `utils.py`
5. Return `CollectionResult`

Example:

```python
from collectors.base import BaseCollector, CollectionResult
from collectors.utils import create_session, log_collection_start, log_collection_end

class MyCollector(BaseCollector):
    def __init__(self):
        self.session = create_session()
    
    @property
    def name(self) -> str:
        return "my_collector"
    
    def collect(self, **kwargs) -> CollectionResult:
        log_collection_start(self.name, **kwargs)
        
        try:
            # Your collection logic here
            data = self._fetch_data()
            
            log_collection_end(self.name, success=True, count=len(data))
            return CollectionResult(success=True, data=data)
        
        except Exception as e:
            error_msg = f"Collection failed: {e}"
            log_collection_end(self.name, success=False, count=0, error=error_msg)
            return CollectionResult(success=False, data=[], error=error_msg)
```

## Best Practices

1. **Always use the session from `create_session()`** - It includes retry logic
2. **Log collection start and end** - Use utility functions for consistency
3. **Handle specific exceptions** - Catch and convert to appropriate error types
4. **Validate data structure** - Ensure output matches expected format
5. **Test error paths** - Use mocking to test all error scenarios
6. **Use type hints** - Helps catch errors early
7. **Document parameters** - Clear docstrings for all public methods

## Logging

Configure logging in your application:

```python
import logging

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
```

The collectors will log:
- Collection start/end
- Retry attempts
- Warnings for partial failures
- Errors with full context

## Performance

- **Session reuse**: HTTP connections are pooled and reused
- **Configurable timeouts**: Prevent hanging requests
- **Retry with backoff**: Reduces load during transient failures
- **Selective parsing**: Continues on partial failures instead of failing completely

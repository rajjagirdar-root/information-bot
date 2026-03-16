# Collector Migration Guide

This guide shows how to migrate existing collectors to use the new `BaseCollector` interface.

## Benefits of Using BaseCollector

1. **Standardized Output**: All collectors output JSON in the same format
2. **Error Handling**: Automatic error catching and reporting
3. **Type Safety**: Clear method signatures with type hints
4. **Validation**: Built-in data validation helpers
5. **Consistency**: Same patterns across all collectors

## Migration Steps

### Step 1: Import the Base Class

```python
from collectors.base import BaseCollector, FetchError, ParseError
```

### Step 2: Inherit from BaseCollector

```python
class MyCollector(BaseCollector):
    def __init__(self, custom_param: str):
        super().__init__(
            name="MyCustomCollector",
            timeout=60,
            metadata={"custom_param": custom_param}
        )
        self.custom_param = custom_param
```

### Step 3: Implement fetch() Method

The `fetch()` method should handle all data retrieval logic:

```python
def fetch(self) -> Any:
    """Fetch raw data from the source."""
    try:
        response = requests.get(
            "https://api.example.com/data",
            timeout=self.timeout
        )
        response.raise_for_status()
        return response.json()
    except requests.RequestException as e:
        raise FetchError(f"Failed to fetch data: {e}")
```

### Step 4: Implement parse() Method

The `parse()` method should transform raw data into a list of dicts:

```python
def parse(self, raw_data: dict) -> list[dict]:
    """Parse and transform raw data."""
    try:
        items = [
            {
                "id": item["id"],
                "name": item["name"],
                "value": item["value"]
            }
            for item in raw_data["items"]
        ]
        
        # Optional: validate data
        self.validate_data(items, required_fields=["id", "name"])
        
        return items
    except (KeyError, TypeError) as e:
        raise ParseError(f"Failed to parse data: {e}")
```

### Step 5: Add Main Block

```python
if __name__ == "__main__":
    import sys
    collector = MyCollector(custom_param="example")
    result = collector.run()
    sys.exit(0 if result.status == "success" else 1)
```

## Example: Hacker News Collector Migration

### Before (Original Code)

```python
# hn.py - Original implementation
import sqlite3
import urllib.request
import json

def fetch_json(url: str):
    with urllib.request.urlopen(url) as response:
        return json.loads(response.read().decode())

def collect(db_path: str = "hn_stories.db", top_n: int = 30) -> list[dict]:
    top_ids = fetch_json("https://hacker-news.firebaseio.com/v0/topstories.json")[:top_n]
    
    stories = []
    for item_id in top_ids:
        story = fetch_json(f"https://hacker-news.firebaseio.com/v0/item/{item_id}.json")
        if story:
            stories.append(story)
    
    # Store in database...
    return stories

if __name__ == "__main__":
    stories = collect()
    print(f"Collected {len(stories)} stories")
```

### After (Using BaseCollector)

```python
# hn.py - New implementation
from collectors.base import BaseCollector, FetchError, ParseError
import urllib.request
import json
from typing import Any

HN_API_BASE = "https://hacker-news.firebaseio.com/v0"

class HackerNewsCollector(BaseCollector):
    def __init__(self, top_n: int = 30):
        super().__init__(
            name="HackerNewsCollector",
            timeout=60,
            metadata={"top_n": top_n}
        )
        self.top_n = top_n
    
    def fetch(self) -> list[dict]:
        """Fetch top stories from Hacker News API."""
        try:
            # Get top story IDs
            with urllib.request.urlopen(f"{HN_API_BASE}/topstories.json") as response:
                top_ids = json.loads(response.read().decode())[:self.top_n]
            
            # Fetch each story
            stories = []
            for item_id in top_ids:
                with urllib.request.urlopen(f"{HN_API_BASE}/item/{item_id}.json") as response:
                    story = json.loads(response.read().decode())
                    if story:
                        stories.append(story)
            
            return stories
        except Exception as e:
            raise FetchError(f"Failed to fetch HN stories: {e}")
    
    def parse(self, raw_data: list[dict]) -> list[dict]:
        """Transform HN story data into standardized format."""
        try:
            items = [
                {
                    "id": story.get("id"),
                    "title": story.get("title"),
                    "url": story.get("url"),
                    "score": story.get("score", 0),
                    "author": story.get("by"),
                    "comments": story.get("descendants", 0),
                    "time": story.get("time"),
                }
                for story in raw_data
                if story.get("id") and story.get("title")
            ]
            
            self.validate_data(items, required_fields=["id", "title"])
            return items
        except Exception as e:
            raise ParseError(f"Failed to parse HN stories: {e}")

if __name__ == "__main__":
    import sys
    collector = HackerNewsCollector(top_n=30)
    result = collector.run()
    sys.exit(0 if result.status == "success" else 1)
```

### Benefits of Migration

**Before:**
- Custom print statements
- No error handling
- No standardized output
- Database logic mixed with collection logic

**After:**
- ✅ Standard JSON output to stdout
- ✅ Comprehensive error handling
- ✅ Separation of concerns (collection vs storage)
- ✅ Type hints and validation
- ✅ Consistent with all other collectors

## Example: GitHub Trending Collector Migration

### Before (Original Code)

```python
# github.py - Partial original implementation
from dataclasses import dataclass
import requests
from bs4 import BeautifulSoup

@dataclass
class TrendingRepo:
    rank: int
    owner: str
    name: str
    # ... more fields

def fetch_trending(language: str = "", since: str = "daily") -> list[TrendingRepo]:
    response = requests.get(f"https://github.com/trending/{language}")
    response.raise_for_status()
    return _parse_trending(response.text)
```

### After (Using BaseCollector)

```python
# github.py - New implementation
from collectors.base import BaseCollector, FetchError, ParseError
from dataclasses import dataclass, asdict
import requests
from bs4 import BeautifulSoup
from typing import Any

@dataclass
class TrendingRepo:
    rank: int
    owner: str
    name: str
    # ... more fields

class GitHubTrendingCollector(BaseCollector):
    def __init__(self, language: str = "", since: str = "daily", limit: int = 25):
        super().__init__(
            name="GitHubTrendingCollector",
            timeout=30,
            metadata={"language": language, "since": since, "limit": limit}
        )
        self.language = language
        self.since = since
        self.limit = limit
    
    def fetch(self) -> str:
        """Fetch GitHub trending page HTML."""
        try:
            url = f"https://github.com/trending/{self.language}" if self.language else "https://github.com/trending"
            headers = {
                "User-Agent": "Mozilla/5.0 (compatible; information-bot/1.0)"
            }
            response = requests.get(
                url,
                params={"since": self.since},
                headers=headers,
                timeout=self.timeout
            )
            response.raise_for_status()
            return response.text
        except requests.RequestException as e:
            raise FetchError(f"Failed to fetch GitHub trending: {e}")
    
    def parse(self, raw_data: str) -> list[dict]:
        """Parse GitHub trending HTML into repo data."""
        try:
            soup = BeautifulSoup(raw_data, "html.parser")
            articles = soup.select("article.Box-row")
            
            repos = []
            for rank, article in enumerate(articles[:self.limit], start=1):
                # ... parsing logic ...
                repo = TrendingRepo(
                    rank=rank,
                    owner=owner,
                    name=name,
                    # ... more fields
                )
                repos.append(asdict(repo))
            
            self.validate_data(repos, required_fields=["rank", "owner", "name"])
            return repos
        except Exception as e:
            raise ParseError(f"Failed to parse trending repos: {e}")

if __name__ == "__main__":
    import sys
    collector = GitHubTrendingCollector(language="python", since="daily")
    result = collector.run()
    sys.exit(0 if result.status == "success" else 1)
```

## Common Patterns

### Pattern 1: Dataclasses with BaseCollector

If your collector uses dataclasses, BaseCollector automatically converts them to dicts:

```python
from dataclasses import dataclass, asdict

@dataclass
class MyItem:
    id: int
    name: str

class MyCollector(BaseCollector):
    def parse(self, raw_data: Any) -> list[dict]:
        # Return list of dataclasses - automatically converted to dicts
        items = [MyItem(id=1, name="test")]
        return [asdict(item) for item in items]  # Or just return items directly
```

### Pattern 2: Optional Metadata

Include useful debugging info in metadata:

```python
def __init__(self, api_key: str):
    super().__init__(
        metadata={
            "api_version": "v2",
            "rate_limit": 1000,
            # Don't include secrets!
        }
    )
```

### Pattern 3: Data Validation

Use the built-in validation helper:

```python
def parse(self, raw_data: Any) -> list[dict]:
    items = [...]  # Parse data
    
    # Ensure all items have required fields
    self.validate_data(items, required_fields=["id", "name", "timestamp"])
    
    return items
```

### Pattern 4: Custom Error Messages

Provide helpful error messages:

```python
def fetch(self) -> Any:
    try:
        response = api_call()
    except APIRateLimitError:
        raise FetchError("API rate limit exceeded. Try again in 1 hour.")
    except APIAuthError:
        raise FetchError("Authentication failed. Check your API key.")
```

## Testing Your Collector

### Manual Test

```bash
python collectors/my_collector.py
```

Expected output (success):
```json
{
  "status": "success",
  "collector": "MyCollector",
  "timestamp": "2024-01-15T10:30:45.123456",
  "count": 42,
  "data": [...],
  "metadata": {...}
}
```

### Error Test

```python
# Test error handling
class TestCollector(BaseCollector):
    def fetch(self):
        raise FetchError("Simulated network error")
    def parse(self, raw_data):
        return []

if __name__ == "__main__":
    collector = TestCollector()
    result = collector.run()  # Should output error JSON
```

## Checklist

When migrating a collector, ensure:

- [ ] Inherits from `BaseCollector`
- [ ] Implements `fetch()` method with proper error handling
- [ ] Implements `parse()` method returning `list[dict]`
- [ ] Uses `FetchError` for retrieval failures
- [ ] Uses `ParseError` for transformation failures
- [ ] Has type hints on all methods
- [ ] Includes docstrings
- [ ] Has `if __name__ == "__main__"` block calling `run()`
- [ ] Exits with proper exit code (0 for success, 1 for error)
- [ ] Outputs only JSON to stdout (no print statements except in run())
- [ ] Validates data when appropriate

## Questions?

See `collectors/base.py` for the full interface documentation and `ExampleCollector` reference implementation.

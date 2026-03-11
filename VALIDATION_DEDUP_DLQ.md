# Schema Validation, Deduplication, and Dead Letter Queue

This document describes the validation, deduplication, and dead-letter queue (DLQ) features added to the information-bot data collection system.

## Overview

These three modules work together to ensure data quality and reliability:

1. **Schema Validation** (`collectors/validation.py`) - Validates data against JSON schemas
2. **Deduplication** (`collectors/deduplication.py`) - Prevents duplicate records
3. **Dead Letter Queue** (`collectors/dlq.py`) - Routes invalid/failed records for inspection and retry

## Features

### Schema Validation

- JSON Schema (Draft 7) validation with full error reporting
- Fallback to basic validation if jsonschema library unavailable
- Common schema definitions for RSS, GitHub, Hacker News items
- Strict and non-strict validation modes
- Support for dataclasses and dictionaries
- Detailed error messages with field-level information

### Deduplication

- Content-based deduplication using cryptographic hashes
- Multiple hash algorithms (MD5, SHA1, SHA256)
- Field-based hashing (hash only specific fields)
- LRU eviction for memory management
- TTL-based expiration
- Multiple storage backends (in-memory, file-based)
- Batch filtering operations

### Dead Letter Queue

- Store failed/invalid items for inspection
- Retry mechanism with configurable max attempts
- Filter by source collector or error type
- Age-based cleanup
- Both in-memory and file-based persistence
- Detailed failure metadata (reason, error type, timestamp)

## Quick Start

### Basic Usage

```python
from collectors.validation import SchemaValidator, get_schema
from collectors.deduplication import Deduplicator, InMemoryStore
from collectors.dlq import FileDLQ

# 1. Schema Validation
schema = get_schema("rss_item")
validator = SchemaValidator(schema)

try:
    validator.validate(item)
    print("Item is valid!")
except ValidationError as e:
    print(f"Validation failed: {e}")

# 2. Deduplication
deduplicator = Deduplicator(
    store=InMemoryStore(max_size=10000),
    hash_fields=["title", "link"]
)

unique_items = deduplicator.filter_duplicates(items)

# 3. Dead Letter Queue
dlq = FileDLQ(directory="/var/log/dlq")

try:
    process_item(item)
except Exception as e:
    dlq.send(item, reason=str(e), error_type=type(e).__name__)
```

### Integrated Pipeline

```python
from collectors.validation import SchemaValidator, get_schema
from collectors.deduplication import Deduplicator, InMemoryStore
from collectors.dlq import FileDLQ

class DataProcessor:
    def __init__(self, schema_name, dlq_directory):
        self.validator = SchemaValidator(get_schema(schema_name))
        self.deduplicator = Deduplicator(
            store=InMemoryStore(max_size=10000),
            hash_fields=["title", "link"]
        )
        self.dlq = FileDLQ(dlq_directory)
    
    def process_batch(self, items):
        # Step 1: Validate
        valid_items = []
        for item in items:
            try:
                if self.validator.validate(item):
                    valid_items.append(item)
            except ValidationError as e:
                self.dlq.send(item, reason=str(e), error_type="ValidationError")
        
        # Step 2: Deduplicate
        unique_items = self.deduplicator.filter_duplicates(valid_items)
        
        return unique_items

# Use it
processor = DataProcessor("rss_item", "/var/log/dlq")
clean_items = processor.process_batch(raw_items)
```

## Detailed Documentation

### Schema Validation

#### Defining Schemas

```python
# Use predefined common schemas
from collectors.validation import get_schema

rss_schema = get_schema("rss_item")
github_schema = get_schema("github_issue")
hn_schema = get_schema("hn_item")

# Or define custom schemas
custom_schema = {
    "type": "object",
    "required": ["id", "title"],
    "properties": {
        "id": {"type": "integer"},
        "title": {"type": "string", "minLength": 1},
        "score": {"type": ["integer", "null"]},
        "tags": {"type": "array", "items": {"type": "string"}}
    }
}
```

#### Validation Modes

```python
from collectors.validation import SchemaValidator

# Strict mode (default) - raises ValidationError on failure
strict_validator = SchemaValidator(schema, strict=True)
try:
    strict_validator.validate(data)
except ValidationError as e:
    print(f"Validation failed: {e}")

# Non-strict mode - returns False and logs warning
lenient_validator = SchemaValidator(schema, strict=False)
if not lenient_validator.validate(data):
    print("Validation failed, but processing continues")
```

#### Validating Lists

```python
validator = SchemaValidator(schema)

# Validates each item in the list
items = [
    {"id": 1, "title": "Item 1"},
    {"id": 2, "title": "Item 2"},
    {"id": "invalid", "title": "Item 3"}  # Will fail
]

try:
    validator.validate(items)
except ValidationError as e:
    print(f"Errors found: {e.errors}")
```

#### Common Schema Definitions

The following schemas are available via `get_schema()`:

- **rss_item**: RSS/Atom feed items
  - Required: `title`, `link`, `feed_url`
  - Optional: `published`, `summary`, `author`, `feed_title`, `fetched_at`

- **github_issue**: GitHub issues
  - Required: `id`, `title`, `url`, `state`
  - Optional: `created_at`, `updated_at`, `author`, `labels`

- **hn_item**: Hacker News items
  - Required: `id`, `title`, `url`
  - Optional: `score`, `author`, `time`, `descendants`

### Deduplication

#### Hash Strategies

```python
from collectors.deduplication import Deduplicator, InMemoryStore

# Hash all fields (default)
dedup_all = Deduplicator()

# Hash only specific fields
dedup_selective = Deduplicator(
    hash_fields=["title", "link"]  # Only these fields determine uniqueness
)

# Different hash algorithms
dedup_md5 = Deduplicator(hash_algorithm="md5")      # Fast, 128-bit
dedup_sha1 = Deduplicator(hash_algorithm="sha1")    # Medium, 160-bit
dedup_sha256 = Deduplicator(hash_algorithm="sha256") # Secure, 256-bit
```

#### Storage Backends

```python
from collectors.deduplication import InMemoryStore, FileStore

# In-memory store (fast, doesn't persist)
memory_store = InMemoryStore(max_size=10000)  # LRU eviction

# File-based store (persists across restarts)
file_store = FileStore("/var/lib/dedup/hashes.json")

dedup = Deduplicator(store=file_store)
```

#### TTL Expiration

```python
# Hashes expire after 24 hours
dedup = Deduplicator(
    ttl_seconds=86400  # 24 hours
)

# Manually cleanup expired hashes
removed_count = dedup.cleanup_expired()
print(f"Removed {removed_count} expired hashes")
```

#### Batch Operations

```python
items = [
    {"id": 1, "title": "A"},
    {"id": 2, "title": "B"},
    {"id": 1, "title": "A"},  # Duplicate
]

# Filter duplicates
unique_items = dedup.filter_duplicates(items, mark_as_seen=True)
# Returns: [{"id": 1, "title": "A"}, {"id": 2, "title": "B"}]

# Check individual items
if dedup.is_duplicate(item):
    print("Already seen this item")
else:
    dedup.mark_seen(item)
```

#### Statistics

```python
stats = dedup.get_stats()
print(f"Store size: {stats['store_size']}")
print(f"Hash algorithm: {stats['hash_algorithm']}")
print(f"TTL: {stats['ttl_seconds']} seconds")
```

### Dead Letter Queue

#### Sending Items to DLQ

```python
from collectors.dlq import FileDLQ

dlq = FileDLQ("/var/log/dlq")

# Send failed item
item_id = dlq.send(
    data={"id": 1, "title": "Failed item"},
    reason="Validation failed: missing required field 'link'",
    error_type="ValidationError",
    source="RSSCollector",
    metadata={"feed_url": "http://example.com/feed"},
    max_retries=3
)
```

#### Retrieving and Inspecting Items

```python
# Get specific item
item = dlq.get(item_id)
print(f"Error: {item.error_type}")
print(f"Reason: {item.reason}")
print(f"Data: {item.data}")
print(f"Retry count: {item.retry_count}/{item.max_retries}")

# List all items
all_items = dlq.list_items()

# Filter by source
rss_failures = dlq.list_items(source="RSSCollector")

# Filter by error type
validation_errors = dlq.list_items(error_type="ValidationError")

# Limit results
recent_failures = dlq.list_items(limit=10)
```

#### Retry Mechanism

```python
# Retry an item
item_data = dlq.retry(item_id)

if item_data:
    # Retry allowed - process again
    try:
        process_item(item_data)
        # Success! Remove from DLQ
        dlq.remove(item_id)
    except Exception as e:
        # Still failing, stays in DLQ with incremented retry count
        pass
else:
    # Max retries exceeded, item auto-removed
    print("Item exceeded max retries and was removed from DLQ")
```

#### Cleanup

```python
# Clear all items
count = dlq.clear()
print(f"Cleared {count} items")

# Clear items older than 7 days
count = dlq.clear(older_than_days=7)
print(f"Cleared {count} old items")
```

#### Statistics

```python
stats = dlq.get_stats()
print(f"Total items: {stats['total_items']}")
print(f"Needs retry: {stats['needs_retry']}")
print(f"Errors by type: {stats['error_counts']}")
print(f"Errors by source: {stats['source_counts']}")
```

#### Storage Backends

```python
from collectors.dlq import InMemoryDLQ, FileDLQ

# In-memory (for testing or short-lived processes)
memory_dlq = InMemoryDLQ()

# File-based (persists across restarts)
file_dlq = FileDLQ("/var/log/dlq")
```

## Testing

Comprehensive test suites are provided:

```bash
# Test schema validation
python test_validation.py

# Test deduplication
python test_deduplication.py

# Test dead letter queue
python test_dlq.py

# Test integrated pipeline
python test_integration.py

# Run all tests
python test_validation.py && python test_deduplication.py && python test_dlq.py && python test_integration.py
```

### Test Coverage

**Validation Tests:**
- Basic validation
- Missing required fields
- Type mismatches
- Nullable fields
- List validation
- Dataclass support
- Common schemas
- Strict vs non-strict modes
- Empty data handling
- Extra fields (additionalProperties)

**Deduplication Tests:**
- Basic duplicate detection
- Field-based hashing
- Batch filtering
- LRU eviction
- TTL expiration
- File store persistence
- Different hash algorithms
- Dataclass support
- Edge cases
- Statistics

**DLQ Tests:**
- Basic send/get operations
- Retry mechanism
- Max retries exceeded
- List and filter operations
- Remove items
- Clear operations
- Age-based cleanup
- File persistence
- Statistics
- Metadata storage

**Integration Tests:**
- Full pipeline (validation → deduplication → DLQ)
- Retry from DLQ
- Multiple batch processing

## Best Practices

### 1. Choose the Right Hash Strategy

```python
# For content-based deduplication (exact content match)
dedup = Deduplicator(hash_fields=None)  # Hash all fields

# For logical deduplication (same article, different metadata)
dedup = Deduplicator(hash_fields=["title", "link"])  # Ignore timestamps, etc.
```

### 2. Set Appropriate TTLs

```python
# For frequently updated sources (news feeds)
dedup = Deduplicator(ttl_seconds=3600)  # 1 hour

# For slowly changing sources (documentation)
dedup = Deduplicator(ttl_seconds=86400 * 7)  # 1 week

# For permanent deduplication
dedup = Deduplicator(ttl_seconds=None)  # Never expire
```

### 3. Handle DLQ Items

```python
# Regular DLQ inspection
dlq_items = dlq.list_items(limit=100)

for item in dlq_items:
    if item.retry_count < item.max_retries:
        # Attempt retry
        data = dlq.retry(item.id)
        try:
            process_item(data)
            dlq.remove(item.id)  # Success!
        except Exception:
            pass  # Will retry later
    else:
        # Max retries exceeded - log for manual inspection
        log_permanent_failure(item)
```

### 4. Persist Critical Data

```python
# Use file-based stores for production
dedup_store = FileStore("/var/lib/dedup/hashes.json")
dlq = FileDLQ("/var/log/dlq")

# Periodically save dedup hashes
if isinstance(dedup.store, FileStore):
    dedup.store.save()
```

### 5. Monitor and Alert

```python
# Check DLQ size regularly
stats = dlq.get_stats()
if stats["total_items"] > 1000:
    alert("DLQ has too many items - investigate!")

# Monitor deduplication rate
dedup_stats = dedup.get_stats()
if dedup_stats["store_size"] > 50000:
    alert("Dedup store is large - consider TTL or cleanup")
```

## Dependencies

```bash
pip install jsonschema>=4.0.0
```

Note: The validation module works without `jsonschema` but provides more limited validation (required fields and basic type checking only).

## Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                    Data Collector                            │
└───────────────────────┬─────────────────────────────────────┘
                        │ raw items
                        ▼
┌─────────────────────────────────────────────────────────────┐
│                Schema Validation                             │
│  - Validate against JSON schema                              │
│  - Check required fields, types, formats                     │
└───────┬─────────────────────────┬───────────────────────────┘
        │ valid                   │ invalid
        ▼                         ▼
┌──────────────────────┐   ┌─────────────────────────────────┐
│   Deduplication      │   │     Dead Letter Queue           │
│  - Hash content      │   │  - Store failed items           │
│  - Filter duplicates │   │  - Enable retry                 │
│  - Manage TTL        │   │  - Track metadata               │
└───────┬──────────────┘   └─────────────────────────────────┘
        │ unique
        ▼
┌─────────────────────────────────────────────────────────────┐
│                    Data Storage                              │
│              (SQLite, PostgreSQL, etc.)                      │
└─────────────────────────────────────────────────────────────┘
```

## Performance Considerations

### Memory Usage

- **InMemoryStore**: O(n) where n = max_size
- **FileStore**: O(n) in memory + disk space
- **Validation**: O(1) per item (negligible)
- **Hashing**: O(m) where m = item size

### Recommendations

- Use `max_size` for InMemoryStore to prevent unbounded growth
- Enable TTL for long-running processes
- Use FileStore for persistence but be aware of slower writes
- Choose MD5 for speed, SHA256 for security
- Hash only necessary fields to reduce computation

## Troubleshooting

### Common Issues

**Issue**: Validation always fails even for correct data
- Check that schema matches your data structure exactly
- Use non-strict mode during development to see warnings
- Verify field types (e.g., integer vs string)

**Issue**: Too many duplicates not being filtered
- Check `hash_fields` - ensure you're hashing the right fields
- Verify data consistency (e.g., URLs with/without trailing slash)
- Check if TTL is too short

**Issue**: DLQ growing unbounded
- Implement regular cleanup: `dlq.clear(older_than_days=7)`
- Fix underlying issues causing validation failures
- Increase `max_retries` if failures are transient

**Issue**: Performance degradation
- Reduce InMemoryStore `max_size`
- Enable TTL to prevent store growth
- Use MD5 instead of SHA256 for faster hashing
- Hash fewer fields

## Future Enhancements

Possible improvements for future versions:

1. **Database-backed stores** (PostgreSQL, Redis)
2. **Distributed deduplication** across multiple instances
3. **Automatic retry scheduling** for DLQ items
4. **Web UI** for DLQ inspection and management
5. **Metrics and monitoring** integration (Prometheus, etc.)
6. **Custom validation functions** beyond JSON Schema
7. **Bloom filters** for probabilistic deduplication
8. **Compression** for file-based stores

## Contributing

When adding new schemas to `COMMON_SCHEMAS`, ensure they:
- Follow JSON Schema Draft 7 specification
- Include all required fields
- Use appropriate types and formats
- Are tested with real-world data

When modifying validation/deduplication/DLQ:
- Add corresponding tests
- Update this documentation
- Maintain backward compatibility
- Consider performance impact

## License

Same as the parent project (information-bot).

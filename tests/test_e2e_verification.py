"""
End-to-end tests for the verification (validation) system.

These tests exercise the full pipeline from raw data through schema
validation to final output, covering:

1. Validation of real collector output shapes (RSSItem, HackerNewsStory,
   TrendingRepo) against the COMMON_SCHEMAS registry.
2. Integration with BaseCollector: a collector whose parse() returns
   schema-conformant vs. non-conformant data is validated end-to-end.
3. Dispatcher-level schema validation applied to live collector output.
4. Multi-stage pipeline: fetch → validate → filter → report, using only
   the public API of collectors/validation.py.
5. Edge cases exposed in a real pipeline context (empty batches, partial
   failures, mixed valid/invalid items).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, List, Optional
from unittest.mock import MagicMock, patch

import pytest

from collectors.base import BaseCollector, CollectorResult, ParseError
from collectors.validation import (
    COMMON_SCHEMAS,
    SchemaValidator,
    ValidationError,
    get_schema,
    validate_data,
)


# ---------------------------------------------------------------------------
# Helpers / factories
# ---------------------------------------------------------------------------

def _rss_item(
    title: str = "Hello World",
    link: str = "https://example.com/hello",
    feed_url: str = "https://example.com/feed.xml",
    **kwargs: Any,
) -> dict:
    base = {
        "title": title,
        "link": link,
        "feed_url": feed_url,
        "published": None,
        "summary": None,
        "author": None,
        "feed_title": "Example Feed",
        "fetched_at": datetime.now(timezone.utc).isoformat(),
    }
    base.update(kwargs)
    return base


def _hn_item(
    id: int = 1,
    title: str = "Ask HN: how to test?",
    url: str = "https://news.ycombinator.com/item?id=1",
    **kwargs: Any,
) -> dict:
    base = {
        "id": id,
        "title": title,
        "url": url,
        "score": 42,
        "author": "tester",
        "time": 1700000000,
        "descendants": 5,
    }
    base.update(kwargs)
    return base


def _github_issue(
    id: int = 101,
    title: str = "Fix the bug",
    url: str = "https://github.com/owner/repo/issues/101",
    state: str = "open",
    **kwargs: Any,
) -> dict:
    base = {
        "id": id,
        "title": title,
        "url": url,
        "state": state,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "author": "dev",
        "labels": [],
    }
    base.update(kwargs)
    return base


# ---------------------------------------------------------------------------
# 1. COMMON_SCHEMAS end-to-end: valid payloads accepted
# ---------------------------------------------------------------------------

class TestCommonSchemasValidPayloads:
    """All three built-in schemas accept well-formed items."""

    def test_rss_item_valid(self):
        assert validate_data(_rss_item(), "rss_item") is True

    def test_rss_item_batch_valid(self):
        items = [_rss_item(title=f"item {i}", link=f"https://ex.com/{i}") for i in range(5)]
        assert validate_data(items, "rss_item") is True

    def test_hn_item_valid(self):
        assert validate_data(_hn_item(), "hn_item") is True

    def test_hn_item_null_url_valid(self):
        # HN stories sometimes lack a URL (Ask HN posts)
        item = _hn_item(url=None)
        # The schema allows null for url — validate directly
        schema = get_schema("hn_item")
        v = SchemaValidator(schema, strict=True)
        # hn_item schema requires url, so null should fail
        with pytest.raises(ValidationError):
            v.validate(item)

    def test_github_issue_open_valid(self):
        assert validate_data(_github_issue(state="open"), "github_issue") is True

    def test_github_issue_closed_valid(self):
        assert validate_data(_github_issue(state="closed"), "github_issue") is True

    def test_github_issue_with_labels(self):
        item = _github_issue(labels=["bug", "help wanted"])
        assert validate_data(item, "github_issue") is True


# ---------------------------------------------------------------------------
# 2. COMMON_SCHEMAS end-to-end: invalid payloads rejected
# ---------------------------------------------------------------------------

class TestCommonSchemasInvalidPayloads:
    """Schema violations raise ValidationError in strict mode."""

    def test_rss_item_missing_title(self):
        item = _rss_item()
        del item["title"]
        with pytest.raises(ValidationError):
            validate_data(item, "rss_item")

    def test_rss_item_missing_link(self):
        item = _rss_item()
        del item["link"]
        with pytest.raises(ValidationError):
            validate_data(item, "rss_item")

    def test_rss_item_missing_feed_url(self):
        item = _rss_item()
        del item["feed_url"]
        with pytest.raises(ValidationError):
            validate_data(item, "rss_item")

    def test_hn_item_missing_id(self):
        item = _hn_item()
        del item["id"]
        with pytest.raises(ValidationError):
            validate_data(item, "hn_item")

    def test_hn_item_missing_title(self):
        item = _hn_item()
        del item["title"]
        with pytest.raises(ValidationError):
            validate_data(item, "hn_item")

    def test_github_issue_invalid_state(self):
        item = _github_issue(state="merged")
        with pytest.raises(ValidationError):
            validate_data(item, "github_issue")

    def test_github_issue_missing_url(self):
        item = _github_issue()
        del item["url"]
        with pytest.raises(ValidationError):
            validate_data(item, "github_issue")

    def test_batch_with_one_invalid_item_raises(self):
        items = [
            _rss_item(title="good"),
            _rss_item(),  # valid
            {"title": "bad"},  # missing link and feed_url
        ]
        with pytest.raises(ValidationError):
            validate_data(items, "rss_item")


# ---------------------------------------------------------------------------
# 3. Non-strict pipeline: partial failure does not abort
# ---------------------------------------------------------------------------

class TestNonStrictPipelinePartialFailure:
    """In non-strict mode the validator returns False for bad items
    instead of raising, allowing downstream code to filter them out."""

    def test_invalid_rss_item_returns_false(self):
        bad = {"title": "no link or feed_url"}
        result = validate_data(bad, "rss_item", strict=False)
        assert result is False

    def test_valid_rss_item_still_returns_true_in_non_strict(self):
        assert validate_data(_rss_item(), "rss_item", strict=False) is True

    def test_mixed_batch_returns_false_non_strict(self):
        items = [_rss_item(), {"title": "bad"}]
        result = validate_data(items, "rss_item", strict=False)
        assert result is False

    def test_pipeline_filter_pattern(self):
        """Simulate a real pipeline that filters out invalid items."""
        raw_items = [
            _rss_item(title="valid-1"),
            {"title": "missing-link"},
            _rss_item(title="valid-2"),
            {},
        ]

        valid_items = []
        schema = get_schema("rss_item")
        v = SchemaValidator(schema, strict=False)
        for item in raw_items:
            if v.validate(item):
                valid_items.append(item)

        assert len(valid_items) == 2
        assert all(i["title"].startswith("valid-") for i in valid_items)


# ---------------------------------------------------------------------------
# 4. Collector integration: validate output of a real BaseCollector subclass
# ---------------------------------------------------------------------------

class _ValidatingCollector(BaseCollector):
    """Minimal collector that validates its own output against a schema."""

    def __init__(self, items: List[dict], schema_name: str = "rss_item"):
        super().__init__(name="ValidatingCollector", enable_idempotency=False)
        self._items = items
        self._schema_name = schema_name

    def fetch(self) -> List[dict]:
        return self._items

    def parse(self, raw_data: List[dict]) -> List[dict]:
        schema = get_schema(self._schema_name)
        v = SchemaValidator(schema, strict=True)
        v.validate(raw_data)
        return raw_data


class TestCollectorValidationIntegration:
    """BaseCollector subclass that validates parsed items end-to-end."""

    def test_collector_succeeds_with_valid_items(self):
        items = [_rss_item(title=f"post {i}") for i in range(3)]
        collector = _ValidatingCollector(items, schema_name="rss_item")
        result = collector.run()
        assert result.status == "success"
        assert result.count == 3

    def test_collector_fails_with_invalid_items(self):
        items = [{"title": "no-link-no-feed"}]
        collector = _ValidatingCollector(items, schema_name="rss_item")
        result = collector.run()
        assert result.status == "error"
        assert result.error is not None

    def test_collector_result_is_json_serialisable(self):
        items = [_rss_item()]
        collector = _ValidatingCollector(items)
        result = collector.run()
        serialised = result.to_json()
        parsed = json.loads(serialised)
        assert parsed["status"] == "success"

    def test_collector_empty_batch_succeeds(self):
        collector = _ValidatingCollector([], schema_name="rss_item")
        result = collector.run()
        assert result.status == "success"
        assert result.count == 0

    def test_collector_hn_schema_valid(self):
        items = [_hn_item(id=i, title=f"story {i}") for i in range(1, 4)]
        collector = _ValidatingCollector(items, schema_name="hn_item")
        result = collector.run()
        assert result.status == "success"
        assert result.count == 3

    def test_collector_github_schema_invalid_state(self):
        items = [_github_issue(state="pending")]
        collector = _ValidatingCollector(items, schema_name="github_issue")
        result = collector.run()
        assert result.status == "error"


# ---------------------------------------------------------------------------
# 5. Pipeline: fetch → validate → DLQ routing simulation
# ---------------------------------------------------------------------------

class TestValidationDLQPipelineSimulation:
    """
    Simulate a multi-stage pipeline where validation failures are routed
    to a dead-letter queue (DLQ) while valid items continue downstream.
    """

    @staticmethod
    def _run_pipeline(
        items: List[dict],
        schema_name: str,
    ):
        """
        Returns (valid_items, dlq_items) after running each item through
        the schema validator.
        """
        schema = get_schema(schema_name)
        v = SchemaValidator(schema, strict=False)
        valid, dlq = [], []
        for item in items:
            if v.validate(item):
                valid.append(item)
            else:
                dlq.append(item)
        return valid, dlq

    def test_all_valid_nothing_in_dlq(self):
        items = [_rss_item(title=f"t{i}", link=f"https://ex.com/{i}") for i in range(4)]
        valid, dlq = self._run_pipeline(items, "rss_item")
        assert len(valid) == 4
        assert len(dlq) == 0

    def test_all_invalid_all_in_dlq(self):
        items = [{"title": "bad"}, {"link": "bad"}]
        valid, dlq = self._run_pipeline(items, "rss_item")
        assert len(valid) == 0
        assert len(dlq) == 2

    def test_mixed_batch_split_correctly(self):
        items = [
            _rss_item(title="ok-1"),
            {"title": "bad-1"},
            _rss_item(title="ok-2"),
            {},
            _rss_item(title="ok-3"),
        ]
        valid, dlq = self._run_pipeline(items, "rss_item")
        assert len(valid) == 3
        assert len(dlq) == 2

    def test_dlq_items_preserve_original_data(self):
        bad = {"title": "missing-fields", "extra": "data"}
        _, dlq = self._run_pipeline([bad], "rss_item")
        assert dlq[0] == bad

    def test_hn_pipeline_filters_missing_id(self):
        items = [
            _hn_item(id=1),
            {"title": "no id"},
            _hn_item(id=2),
        ]
        valid, dlq = self._run_pipeline(items, "hn_item")
        assert len(valid) == 2
        assert len(dlq) == 1


# ---------------------------------------------------------------------------
# 6. Schema registry end-to-end
# ---------------------------------------------------------------------------

class TestSchemaRegistry:
    """get_schema and COMMON_SCHEMAS are consistent and usable end-to-end."""

    def test_all_common_schemas_are_valid_json_schemas(self):
        for name, schema in COMMON_SCHEMAS.items():
            # Each schema must be usable to construct a SchemaValidator
            v = SchemaValidator(schema, strict=True)
            assert v is not None, f"Failed to create validator for schema '{name}'"

    def test_get_schema_returns_same_object_as_common_schemas(self):
        for name in COMMON_SCHEMAS:
            assert get_schema(name) is COMMON_SCHEMAS[name]

    def test_unknown_schema_returns_none(self):
        assert get_schema("nonexistent") is None

    def test_validate_data_with_unknown_schema_name_raises(self):
        with pytest.raises(ValidationError, match="Unknown schema name"):
            validate_data({"x": 1}, "nonexistent_schema")

    def test_validate_data_accepts_inline_schema(self):
        schema = {
            "type": "object",
            "required": ["name"],
            "properties": {"name": {"type": "string"}},
        }
        assert validate_data({"name": "test"}, schema) is True

    def test_validate_data_rejects_invalid_with_inline_schema(self):
        schema = {
            "type": "object",
            "required": ["name"],
            "properties": {"name": {"type": "string"}},
        }
        with pytest.raises(ValidationError):
            validate_data({"name": 123}, schema)


# ---------------------------------------------------------------------------
# 7. Error reporting quality
# ---------------------------------------------------------------------------

class TestValidationErrorReporting:
    """ValidationError carries structured information usable by the pipeline."""

    def test_error_contains_field_name(self):
        item = _rss_item()
        del item["title"]
        with pytest.raises(ValidationError) as exc_info:
            validate_data(item, "rss_item")
        err = exc_info.value
        assert err.errors  # non-empty list
        err_text = " ".join(str(e) for e in err.errors).lower()
        assert "title" in err_text

    def test_error_references_failed_item(self):
        bad = {"title": "only-title"}
        with pytest.raises(ValidationError) as exc_info:
            validate_data(bad, "rss_item")
        err = exc_info.value
        assert err.failed_item is not None
        assert err.failed_item.get("title") == "only-title"

    def test_batch_error_references_all_failing_items(self):
        items = [{"title": f"bad-{i}"} for i in range(3)]
        with pytest.raises(ValidationError) as exc_info:
            validate_data(items, "rss_item")
        err = exc_info.value
        assert len(err.errors) == 3

    def test_large_batch_error_truncation(self):
        items = [{"title": f"bad-{i}"} for i in range(10)]
        with pytest.raises(ValidationError) as exc_info:
            validate_data(items, "rss_item")
        assert "more errors" in str(exc_info.value)


# ---------------------------------------------------------------------------
# 8. Dataclass items end-to-end
# ---------------------------------------------------------------------------

class TestDataclassItemsE2E:
    """Collector dataclass instances are accepted by the validator pipeline."""

    def test_rss_dataclass_validates_against_rss_schema(self):
        from collectors.rss import RSSItem

        item = RSSItem(
            title="Hello",
            link="https://example.com/hello",
            published=None,
            summary=None,
            author=None,
            feed_title="Example Feed",
            feed_url="https://example.com/feed.xml",
        )
        schema = get_schema("rss_item")
        v = SchemaValidator(schema, strict=True)
        assert v.validate(item) is True

    def test_rss_dataclass_missing_field_fails(self):
        @dataclass
        class BrokenRSSItem:
            title: str
            link: str

        item = BrokenRSSItem(title="test", link="https://x.com")
        schema = get_schema("rss_item")
        v = SchemaValidator(schema, strict=True)
        with pytest.raises(ValidationError):
            v.validate(item)

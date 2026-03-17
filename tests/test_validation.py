"""
Tests for collectors/validation.py
"""
import logging
from dataclasses import dataclass
from unittest.mock import patch

import pytest

from collectors.validation import (
    COMMON_SCHEMAS,
    SchemaValidator,
    ValidationError,
    get_schema,
    validate_data,
)


# ---------------------------------------------------------------------------
# ValidationError tests
# ---------------------------------------------------------------------------

class TestValidationError:
    def test_message(self):
        err = ValidationError("bad data")
        assert str(err) == "bad data"

    def test_errors_list(self):
        err = ValidationError("bad", errors=["field1 missing", "field2 wrong type"])
        assert err.errors == ["field1 missing", "field2 wrong type"]

    def test_failed_item(self):
        item = {"title": 123}
        err = ValidationError("bad", failed_item=item)
        assert err.failed_item == item

    def test_defaults(self):
        err = ValidationError("msg")
        assert err.errors == []
        assert err.failed_item is None


# ---------------------------------------------------------------------------
# SchemaValidator — strict mode (default)
# ---------------------------------------------------------------------------

SIMPLE_SCHEMA = {
    "type": "object",
    "required": ["title", "link"],
    "properties": {
        "title": {"type": "string"},
        "link": {"type": "string"},
        "count": {"type": "integer"},
        "optional": {"type": ["string", "null"]},
    },
}


class TestSchemaValidatorStrict:
    def test_valid_item_returns_true(self):
        v = SchemaValidator(SIMPLE_SCHEMA, strict=True)
        assert v.validate({"title": "Hello", "link": "http://example.com"}) is True

    def test_missing_required_field_raises(self):
        v = SchemaValidator(SIMPLE_SCHEMA, strict=True)
        with pytest.raises(ValidationError):
            v.validate({"title": "Hello"})  # "link" missing

    def test_valid_list_returns_true(self):
        v = SchemaValidator(SIMPLE_SCHEMA, strict=True)
        items = [
            {"title": "a", "link": "http://a.com"},
            {"title": "b", "link": "http://b.com"},
        ]
        assert v.validate(items) is True

    def test_invalid_list_raises(self):
        v = SchemaValidator(SIMPLE_SCHEMA, strict=True)
        items = [
            {"title": "a", "link": "http://a.com"},
            {"title": "b"},  # missing link
        ]
        with pytest.raises(ValidationError):
            v.validate(items)

    def test_non_dict_raises(self):
        v = SchemaValidator(SIMPLE_SCHEMA, strict=True)
        with pytest.raises(ValidationError, match="Expected dict or dataclass"):
            v.validate("not a dict")

    def test_integer_non_dict_raises(self):
        v = SchemaValidator(SIMPLE_SCHEMA, strict=True)
        with pytest.raises(ValidationError, match="Expected dict or dataclass"):
            v.validate(42)


class TestSchemaValidatorNonStrict:
    def test_invalid_item_returns_false(self):
        v = SchemaValidator(SIMPLE_SCHEMA, strict=False)
        result = v.validate({"title": "Hello"})  # missing "link"
        assert result is False

    def test_invalid_item_logs_warning(self, caplog):
        v = SchemaValidator(SIMPLE_SCHEMA, strict=False)
        with caplog.at_level(logging.WARNING):
            v.validate({"title": "Hello"})
        assert len(caplog.records) > 0

    def test_invalid_list_returns_false(self):
        v = SchemaValidator(SIMPLE_SCHEMA, strict=False)
        result = v.validate([{"title": "a"}])  # missing "link"
        assert result is False

    def test_valid_item_returns_true(self):
        v = SchemaValidator(SIMPLE_SCHEMA, strict=False)
        assert v.validate({"title": "a", "link": "http://a.com"}) is True


class TestSchemaValidatorDataclass:
    def test_dataclass_is_validated(self):
        @dataclass
        class Item:
            title: str
            link: str

        v = SchemaValidator(SIMPLE_SCHEMA, strict=True)
        assert v.validate(Item(title="hi", link="http://x.com")) is True

    def test_invalid_dataclass_raises(self):
        @dataclass
        class Item:
            title: str

        v = SchemaValidator(SIMPLE_SCHEMA, strict=True)
        with pytest.raises(ValidationError):
            v.validate(Item(title="hi"))  # missing "link" in schema sense — no, "link" is not a field
            # Actually, dataclass only has title, link is missing from the dict


# ---------------------------------------------------------------------------
# SchemaValidator — list with >5 errors truncation
# ---------------------------------------------------------------------------

class TestSchemaValidatorErrorTruncation:
    def test_more_than_5_errors_truncated_message(self):
        v = SchemaValidator(SIMPLE_SCHEMA, strict=True)
        # Create 7 invalid items — each missing "link"
        items = [{"title": f"item{i}"} for i in range(7)]
        with pytest.raises(ValidationError) as exc_info:
            v.validate(items)
        assert "more errors" in str(exc_info.value)


# ---------------------------------------------------------------------------
# SchemaValidator — basic validation fallback (no jsonschema)
# ---------------------------------------------------------------------------

class TestSchemaValidatorBasic:
    """Test basic validation path (used when jsonschema is unavailable)."""

    def _make_basic_validator(self, schema, strict=True):
        """Create a validator that uses basic validation by patching out jsonschema."""
        import collectors.validation as val_module
        original = val_module.JSONSCHEMA_AVAILABLE
        val_module.JSONSCHEMA_AVAILABLE = False
        try:
            v = SchemaValidator(schema, strict=strict)
        finally:
            val_module.JSONSCHEMA_AVAILABLE = original
        # Force basic mode at runtime too
        v.validator = None
        return v

    def test_basic_valid_item(self):
        v = self._make_basic_validator(SIMPLE_SCHEMA)
        assert v.validate({"title": "hi", "link": "http://x.com"}) is True

    def test_basic_missing_required(self):
        v = self._make_basic_validator(SIMPLE_SCHEMA)
        with pytest.raises(ValidationError, match="Missing required fields"):
            v.validate({"title": "hi"})

    def test_basic_type_mismatch(self):
        v = self._make_basic_validator(SIMPLE_SCHEMA)
        with pytest.raises(ValidationError, match="Type validation failed"):
            v.validate({"title": 123, "link": "http://x.com"})

    def test_basic_optional_field_with_null_allowed(self):
        v = self._make_basic_validator(SIMPLE_SCHEMA)
        # "optional" allows ["string", "null"]
        assert v.validate({"title": "hi", "link": "http://x.com", "optional": None}) is True
        assert v.validate({"title": "hi", "link": "http://x.com", "optional": "val"}) is True

    def test_basic_integer_type(self):
        v = self._make_basic_validator(SIMPLE_SCHEMA)
        assert v.validate({"title": "hi", "link": "http://x.com", "count": 5}) is True

    def test_basic_integer_type_wrong(self):
        v = self._make_basic_validator(SIMPLE_SCHEMA)
        with pytest.raises(ValidationError):
            v.validate({"title": "hi", "link": "http://x.com", "count": "not-int"})

    def test_basic_unknown_type_passes(self):
        schema = {
            "type": "object",
            "required": ["x"],
            "properties": {"x": {"type": "unknowntype"}},
        }
        v = self._make_basic_validator(schema)
        # unknown type → always passes
        assert v.validate({"x": "anything"}) is True

    def test_basic_non_strict_returns_false_on_missing(self):
        v = self._make_basic_validator(SIMPLE_SCHEMA, strict=False)
        result = v.validate({"title": "hi"})
        assert result is False


# ---------------------------------------------------------------------------
# Type map edge cases
# ---------------------------------------------------------------------------

class TestCheckBasicType:
    def setup_method(self):
        self.v = SchemaValidator(SIMPLE_SCHEMA, strict=True)

    def test_string_type(self):
        assert self.v._check_basic_type("hello", "string") is True
        assert self.v._check_basic_type(123, "string") is False

    def test_number_type(self):
        assert self.v._check_basic_type(1.5, "number") is True
        assert self.v._check_basic_type(1, "number") is True
        assert self.v._check_basic_type("x", "number") is False

    def test_integer_type(self):
        assert self.v._check_basic_type(5, "integer") is True
        assert self.v._check_basic_type(5.0, "integer") is False

    def test_boolean_type(self):
        assert self.v._check_basic_type(True, "boolean") is True
        assert self.v._check_basic_type(1, "boolean") is False

    def test_array_type(self):
        assert self.v._check_basic_type([], "array") is True
        assert self.v._check_basic_type({}, "array") is False

    def test_object_type(self):
        assert self.v._check_basic_type({}, "object") is True
        assert self.v._check_basic_type([], "object") is False

    def test_null_type(self):
        assert self.v._check_basic_type(None, "null") is True
        assert self.v._check_basic_type("", "null") is False

    def test_list_of_types(self):
        assert self.v._check_basic_type(None, ["string", "null"]) is True
        assert self.v._check_basic_type("hi", ["string", "null"]) is True
        assert self.v._check_basic_type(5, ["string", "null"]) is False

    def test_unknown_type_returns_true(self):
        assert self.v._check_basic_type("anything", "customtype") is True


# ---------------------------------------------------------------------------
# get_schema and validate_data
# ---------------------------------------------------------------------------

class TestGetSchema:
    def test_known_schemas_returned(self):
        for name in ("rss_item", "github_issue", "hn_item"):
            schema = get_schema(name)
            assert schema is not None
            assert isinstance(schema, dict)

    def test_unknown_schema_returns_none(self):
        assert get_schema("nonexistent_schema") is None


class TestValidateData:
    def test_valid_rss_item_by_name(self):
        item = {"title": "Hello", "link": "http://example.com", "feed_url": "http://feed.com"}
        result = validate_data(item, "rss_item")
        assert result is True

    def test_invalid_rss_item_raises(self):
        item = {"title": "Hello"}  # missing link and feed_url
        with pytest.raises(ValidationError):
            validate_data(item, "rss_item")

    def test_unknown_schema_name_raises(self):
        with pytest.raises(ValidationError, match="Unknown schema name"):
            validate_data({"a": 1}, "no_such_schema")

    def test_dict_schema_accepted(self):
        schema = {"type": "object", "required": ["x"], "properties": {"x": {"type": "string"}}}
        assert validate_data({"x": "hello"}, schema) is True

    def test_non_strict_returns_false_on_failure(self):
        item = {"title": "Hello"}  # missing required fields
        result = validate_data(item, "rss_item", strict=False)
        assert result is False

    def test_valid_github_issue_by_name(self):
        item = {
            "id": 1,
            "title": "Bug fix",
            "url": "http://github.com/owner/repo/issues/1",
            "state": "open",
        }
        result = validate_data(item, "github_issue")
        assert result is True

    def test_valid_hn_item_by_name(self):
        item = {
            "id": 12345,
            "title": "Show HN: Something cool",
            "url": "http://example.com",
        }
        result = validate_data(item, "hn_item")
        assert result is True

    def test_list_of_valid_items(self):
        items = [
            {"title": "a", "link": "http://a.com", "feed_url": "http://feed.com"},
            {"title": "b", "link": "http://b.com", "feed_url": "http://feed.com"},
        ]
        assert validate_data(items, "rss_item") is True

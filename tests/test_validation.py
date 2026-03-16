"""
Tests for collectors/validation.py

Covers:
- ValidationError construction
- SchemaValidator: valid data, missing required fields, type errors, strict/non-strict
- SchemaValidator with jsonschema and fallback (basic) validation
- validate_data convenience function
- get_schema helper
- COMMON_SCHEMAS registry
- Dataclass input handling
- List-of-items validation
"""

from dataclasses import dataclass
from typing import Optional
from unittest.mock import patch

import pytest

from collectors.validation import (
    COMMON_SCHEMAS,
    SchemaValidator,
    ValidationError,
    get_schema,
    validate_data,
)

BASIC_SCHEMA = {
    "type": "object",
    "required": ["title", "link"],
    "properties": {
        "title": {"type": "string"},
        "link": {"type": "string"},
        "score": {"type": ["integer", "null"]},
    },
}


# ---------------------------------------------------------------------------
# ValidationError
# ---------------------------------------------------------------------------

class TestValidationError:
    def test_default_errors_list(self):
        err = ValidationError("oops")
        assert err.errors == []
        assert err.failed_item is None

    def test_with_errors_and_item(self):
        err = ValidationError("bad", errors=["missing x"], failed_item={"a": 1})
        assert err.errors == ["missing x"]
        assert err.failed_item == {"a": 1}

    def test_str(self):
        err = ValidationError("something went wrong")
        assert "something went wrong" in str(err)


# ---------------------------------------------------------------------------
# SchemaValidator — single item
# ---------------------------------------------------------------------------

class TestSchemaValidatorSingle:
    def test_valid_item_returns_true(self):
        v = SchemaValidator(BASIC_SCHEMA)
        assert v.validate({"title": "Hello", "link": "http://example.com"}) is True

    def test_missing_required_raises_strict(self):
        v = SchemaValidator(BASIC_SCHEMA, strict=True)
        with pytest.raises(ValidationError):
            v.validate({"title": "No link"})

    def test_missing_required_logs_in_non_strict(self):
        v = SchemaValidator(BASIC_SCHEMA, strict=False)
        result = v.validate({"title": "No link"})
        assert result is False

    def test_non_dict_raises_validation_error(self):
        v = SchemaValidator(BASIC_SCHEMA)
        with pytest.raises(ValidationError):
            v.validate("not a dict")

    def test_nullable_field_passes_null(self):
        v = SchemaValidator(BASIC_SCHEMA)
        assert v.validate({"title": "T", "link": "L", "score": None}) is True

    def test_nullable_field_passes_int(self):
        v = SchemaValidator(BASIC_SCHEMA)
        assert v.validate({"title": "T", "link": "L", "score": 42}) is True


# ---------------------------------------------------------------------------
# SchemaValidator — list of items
# ---------------------------------------------------------------------------

class TestSchemaValidatorList:
    def test_valid_list(self):
        v = SchemaValidator(BASIC_SCHEMA)
        items = [
            {"title": "A", "link": "http://a.com"},
            {"title": "B", "link": "http://b.com"},
        ]
        assert v.validate(items) is True

    def test_list_with_one_invalid_strict(self):
        v = SchemaValidator(BASIC_SCHEMA, strict=True)
        items = [
            {"title": "A", "link": "http://a.com"},
            {"title": "B"},  # missing link
        ]
        with pytest.raises(ValidationError):
            v.validate(items)

    def test_list_with_one_invalid_non_strict(self):
        v = SchemaValidator(BASIC_SCHEMA, strict=False)
        items = [
            {"title": "A", "link": "http://a.com"},
            {"title": "B"},
        ]
        result = v.validate(items)
        assert result is False

    def test_empty_list_is_valid(self):
        v = SchemaValidator(BASIC_SCHEMA)
        assert v.validate([]) is True


# ---------------------------------------------------------------------------
# Basic (fallback) validation without jsonschema
# ---------------------------------------------------------------------------

class TestBasicValidation:
    """Test _validate_basic path by patching out jsonschema."""

    def test_basic_missing_required(self):
        with patch("collectors.validation.JSONSCHEMA_AVAILABLE", False):
            v = SchemaValidator(BASIC_SCHEMA, strict=True)
            with pytest.raises(ValidationError, match="Missing required fields"):
                v.validate({"title": "only title"})

    def test_basic_type_error(self):
        schema = {
            "type": "object",
            "required": ["count"],
            "properties": {
                "count": {"type": "integer"},
            },
        }
        with patch("collectors.validation.JSONSCHEMA_AVAILABLE", False):
            v = SchemaValidator(schema, strict=True)
            with pytest.raises(ValidationError):
                v.validate({"count": "not-an-int"})

    def test_basic_valid_passes(self):
        with patch("collectors.validation.JSONSCHEMA_AVAILABLE", False):
            v = SchemaValidator(BASIC_SCHEMA, strict=True)
            result = v.validate({"title": "T", "link": "L"})
            assert result is True

    def test_basic_unknown_type_skips_check(self):
        schema = {
            "type": "object",
            "required": [],
            "properties": {
                "value": {"type": "something_unknown"},
            },
        }
        with patch("collectors.validation.JSONSCHEMA_AVAILABLE", False):
            v = SchemaValidator(schema, strict=True)
            assert v.validate({"value": 42}) is True

    def test_basic_type_array_of_types(self):
        schema = {
            "type": "object",
            "required": [],
            "properties": {
                "x": {"type": ["string", "null"]},
            },
        }
        with patch("collectors.validation.JSONSCHEMA_AVAILABLE", False):
            v = SchemaValidator(schema, strict=True)
            assert v.validate({"x": None}) is True
            assert v.validate({"x": "hello"}) is True

    def test_basic_non_strict_logs_missing(self):
        with patch("collectors.validation.JSONSCHEMA_AVAILABLE", False):
            v = SchemaValidator(BASIC_SCHEMA, strict=False)
            result = v.validate({"title": "only"})
            assert result is False


# ---------------------------------------------------------------------------
# Dataclass inputs
# ---------------------------------------------------------------------------

class TestDataclassInput:
    def test_dataclass_valid(self):
        @dataclass
        class Item:
            title: str
            link: str

        v = SchemaValidator(BASIC_SCHEMA)
        assert v.validate(Item(title="T", link="L")) is True

    def test_dataclass_missing_field(self):
        schema = {
            "type": "object",
            "required": ["title", "link", "extra"],
            "properties": {},
        }
        with patch("collectors.validation.JSONSCHEMA_AVAILABLE", False):
            @dataclass
            class Item:
                title: str
                link: str

            v = SchemaValidator(schema, strict=True)
            with pytest.raises(ValidationError):
                v.validate(Item(title="T", link="L"))


# ---------------------------------------------------------------------------
# get_schema / validate_data convenience helpers
# ---------------------------------------------------------------------------

class TestGetSchema:
    def test_known_schema_names(self):
        for name in ("rss_item", "github_issue", "hn_item"):
            schema = get_schema(name)
            assert schema is not None
            assert "required" in schema

    def test_unknown_schema_returns_none(self):
        assert get_schema("nonexistent_schema_xyz") is None


class TestValidateData:
    def test_with_dict_schema(self):
        assert validate_data({"title": "T", "link": "L"}, BASIC_SCHEMA) is True

    def test_with_schema_name(self):
        item = {"title": "Test", "link": "http://x.com", "feed_url": "http://feed.com"}
        result = validate_data(item, "rss_item", strict=False)
        # Should run without error (valid or not, just testing no exceptions)
        assert isinstance(result, bool)

    def test_unknown_schema_name_raises(self):
        with pytest.raises(ValidationError, match="Unknown schema name"):
            validate_data({"a": 1}, "totally_unknown_schema")

    def test_non_strict_returns_false_on_invalid(self):
        result = validate_data({"title": "only"}, BASIC_SCHEMA, strict=False)
        assert result is False


# ---------------------------------------------------------------------------
# COMMON_SCHEMAS registry
# ---------------------------------------------------------------------------

class TestCommonSchemas:
    def test_schemas_exist(self):
        assert "rss_item" in COMMON_SCHEMAS
        assert "github_issue" in COMMON_SCHEMAS
        assert "hn_item" in COMMON_SCHEMAS

    def test_rss_item_required_fields(self):
        schema = COMMON_SCHEMAS["rss_item"]
        assert "title" in schema["required"]
        assert "link" in schema["required"]
        assert "feed_url" in schema["required"]

    def test_github_issue_required_fields(self):
        schema = COMMON_SCHEMAS["github_issue"]
        assert "id" in schema["required"]
        assert "title" in schema["required"]
        assert "url" in schema["required"]
        assert "state" in schema["required"]

    def test_hn_item_required_fields(self):
        schema = COMMON_SCHEMAS["hn_item"]
        assert "id" in schema["required"]
        assert "title" in schema["required"]
        assert "url" in schema["required"]

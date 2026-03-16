#!/usr/bin/env python3
"""
Tests for schema validation module.

Tests schema validation edge cases including:
- Valid and invalid data
- Missing required fields
- Type mismatches
- Custom schemas
- Common schema definitions
- Strict vs non-strict mode
- Dataclass handling
"""

import sys
from dataclasses import dataclass
from typing import Optional

# Test with and without jsonschema library
try:
    import jsonschema
    JSONSCHEMA_AVAILABLE = True
except ImportError:
    JSONSCHEMA_AVAILABLE = False
    print("WARNING: jsonschema not installed, testing basic validation only", file=sys.stderr)

from collectors.validation import (
    SchemaValidator,
    ValidationError,
    validate_data,
    get_schema,
    COMMON_SCHEMAS
)


@dataclass
class TestItem:
    """Test dataclass for validation."""
    title: str
    link: str
    score: Optional[int] = None


def test_basic_validation():
    """Test basic schema validation."""
    print("\n=== Test: Basic Validation ===")
    
    schema = {
        "type": "object",
        "required": ["title", "link"],
        "properties": {
            "title": {"type": "string"},
            "link": {"type": "string"},
            "score": {"type": ["integer", "null"]}
        }
    }
    
    validator = SchemaValidator(schema)
    
    # Valid data
    valid_data = {"title": "Test", "link": "http://example.com", "score": 10}
    try:
        validator.validate(valid_data)
        print("✓ Valid data passed")
    except ValidationError as e:
        print(f"✗ Valid data failed: {e}")
        return False
    
    return True


def test_missing_required_fields():
    """Test validation with missing required fields."""
    print("\n=== Test: Missing Required Fields ===")
    
    schema = {
        "type": "object",
        "required": ["title", "link", "author"],
        "properties": {
            "title": {"type": "string"},
            "link": {"type": "string"},
            "author": {"type": "string"}
        }
    }
    
    validator = SchemaValidator(schema)
    
    # Missing 'author' field
    invalid_data = {"title": "Test", "link": "http://example.com"}
    
    try:
        validator.validate(invalid_data)
        print("✗ Missing field validation should have failed")
        return False
    except ValidationError as e:
        if "author" in str(e).lower():
            print(f"✓ Missing field detected: {e}")
            return True
        else:
            print(f"✗ Wrong error message: {e}")
            return False


def test_type_mismatch():
    """Test validation with type mismatches."""
    print("\n=== Test: Type Mismatch ===")
    
    schema = {
        "type": "object",
        "required": ["title", "score"],
        "properties": {
            "title": {"type": "string"},
            "score": {"type": "integer"}
        }
    }
    
    validator = SchemaValidator(schema)
    
    # score should be integer, not string
    invalid_data = {"title": "Test", "score": "not a number"}
    
    try:
        validator.validate(invalid_data)
        print("✗ Type mismatch validation should have failed")
        return False
    except ValidationError as e:
        print(f"✓ Type mismatch detected: {e}")
        return True


def test_nullable_fields():
    """Test validation with nullable fields."""
    print("\n=== Test: Nullable Fields ===")
    
    schema = {
        "type": "object",
        "required": ["title"],
        "properties": {
            "title": {"type": "string"},
            "author": {"type": ["string", "null"]},
            "score": {"type": ["integer", "null"]}
        }
    }
    
    validator = SchemaValidator(schema)
    
    # Test with null values
    test_cases = [
        {"title": "Test", "author": None, "score": None},
        {"title": "Test", "author": "Alice", "score": 10},
        {"title": "Test", "author": None, "score": 10},
        {"title": "Test"},  # Optional fields can be missing
    ]
    
    for i, data in enumerate(test_cases):
        try:
            validator.validate(data)
            print(f"✓ Case {i+1} passed: {data}")
        except ValidationError as e:
            print(f"✗ Case {i+1} failed: {e}")
            return False
    
    return True


def test_list_validation():
    """Test validation of lists of items."""
    print("\n=== Test: List Validation ===")
    
    schema = {
        "type": "object",
        "required": ["id", "name"],
        "properties": {
            "id": {"type": "integer"},
            "name": {"type": "string"}
        }
    }
    
    validator = SchemaValidator(schema)
    
    # Mix of valid and invalid items
    items = [
        {"id": 1, "name": "Alice"},
        {"id": 2, "name": "Bob"},
        {"id": "invalid", "name": "Charlie"},  # Invalid: id should be integer
        {"name": "Dave"}  # Invalid: missing id
    ]
    
    try:
        validator.validate(items)
        print("✗ Should have failed on invalid items")
        return False
    except ValidationError as e:
        # Check that error mentions both problematic items
        error_str = str(e)
        if "item 2" in error_str.lower() and "item 3" in error_str.lower():
            print(f"✓ Detected errors in list: {e}")
            return True
        else:
            print(f"✗ Error message incomplete: {e}")
            return False


def test_dataclass_validation():
    """Test validation of dataclass instances."""
    print("\n=== Test: Dataclass Validation ===")
    
    schema = {
        "type": "object",
        "required": ["title", "link"],
        "properties": {
            "title": {"type": "string"},
            "link": {"type": "string"},
            "score": {"type": ["integer", "null"]}
        }
    }
    
    validator = SchemaValidator(schema)
    
    # Test with dataclass
    item = TestItem(title="Test", link="http://example.com", score=10)
    
    try:
        validator.validate(item)
        print(f"✓ Dataclass validation passed: {item}")
        return True
    except ValidationError as e:
        print(f"✗ Dataclass validation failed: {e}")
        return False


def test_common_schemas():
    """Test predefined common schemas."""
    print("\n=== Test: Common Schemas ===")
    
    # Test RSS item schema
    rss_schema = get_schema("rss_item")
    if not rss_schema:
        print("✗ RSS schema not found")
        return False
    
    validator = SchemaValidator(rss_schema)
    
    valid_rss = {
        "title": "Test Article",
        "link": "http://example.com/article",
        "published": "2024-01-01T00:00:00Z",
        "summary": "This is a test",
        "author": "Alice",
        "feed_title": "Test Feed",
        "feed_url": "http://example.com/feed",
        "fetched_at": "2024-01-01T00:00:00Z"
    }
    
    try:
        validator.validate(valid_rss)
        print("✓ RSS item validation passed")
    except ValidationError as e:
        print(f"✗ RSS item validation failed: {e}")
        return False
    
    # Test with missing required field
    invalid_rss = {"title": "Test", "summary": "Missing link and feed_url"}
    
    try:
        validator.validate(invalid_rss)
        print("✗ Should have failed on missing required fields")
        return False
    except ValidationError as e:
        print(f"✓ Missing RSS fields detected: {e}")
    
    return True


def test_strict_vs_non_strict():
    """Test strict vs non-strict validation mode."""
    print("\n=== Test: Strict vs Non-Strict Mode ===")
    
    schema = {
        "type": "object",
        "required": ["id"],
        "properties": {
            "id": {"type": "integer"}
        }
    }
    
    invalid_data = {"id": "not an integer"}
    
    # Strict mode (default)
    strict_validator = SchemaValidator(schema, strict=True)
    try:
        strict_validator.validate(invalid_data)
        print("✗ Strict mode should have raised ValidationError")
        return False
    except ValidationError:
        print("✓ Strict mode raised ValidationError as expected")
    
    # Non-strict mode
    non_strict_validator = SchemaValidator(schema, strict=False)
    try:
        result = non_strict_validator.validate(invalid_data)
        if result is False:
            print("✓ Non-strict mode returned False (logged warning)")
        else:
            print("✗ Non-strict mode should return False for invalid data")
            return False
    except ValidationError:
        print("✗ Non-strict mode should not raise ValidationError")
        return False
    
    return True


def test_convenience_function():
    """Test validate_data convenience function."""
    print("\n=== Test: Convenience Function ===")
    
    # Test with schema name
    valid_rss = {
        "title": "Test",
        "link": "http://example.com",
        "feed_url": "http://example.com/feed",
        "feed_title": "Test Feed",
        "fetched_at": "2024-01-01T00:00:00Z"
    }
    
    try:
        validate_data(valid_rss, schema="rss_item")
        print("✓ validate_data with schema name passed")
    except ValidationError as e:
        print(f"✗ validate_data failed: {e}")
        return False
    
    # Test with custom schema dict
    custom_schema = {
        "type": "object",
        "required": ["name"],
        "properties": {"name": {"type": "string"}}
    }
    
    try:
        validate_data({"name": "Test"}, schema=custom_schema)
        print("✓ validate_data with custom schema passed")
    except ValidationError as e:
        print(f"✗ validate_data with custom schema failed: {e}")
        return False
    
    return True


def test_empty_data():
    """Test validation with edge cases like empty data."""
    print("\n=== Test: Edge Cases - Empty Data ===")
    
    schema = {
        "type": "object",
        "required": ["id"],
        "properties": {"id": {"type": "integer"}}
    }
    
    validator = SchemaValidator(schema)
    
    # Empty dict
    try:
        validator.validate({})
        print("✗ Empty dict should fail validation")
        return False
    except ValidationError as e:
        print(f"✓ Empty dict rejected: {e}")
    
    # Empty list
    try:
        result = validator.validate([])
        print("✓ Empty list passed (no items to validate)")
    except ValidationError as e:
        print(f"✗ Empty list should pass: {e}")
        return False
    
    return True


def test_extra_fields():
    """Test validation with extra fields not in schema."""
    print("\n=== Test: Extra Fields (Additional Properties) ===")
    
    schema = {
        "type": "object",
        "required": ["id"],
        "properties": {
            "id": {"type": "integer"},
            "name": {"type": "string"}
        },
        "additionalProperties": False  # Disallow extra fields
    }
    
    # Only test if jsonschema is available (basic validator ignores additionalProperties)
    if not JSONSCHEMA_AVAILABLE:
        print("⊘ Skipping (requires jsonschema library)")
        return True
    
    validator = SchemaValidator(schema)
    
    # Data with extra field
    data_with_extra = {"id": 1, "name": "Test", "extra": "field"}
    
    try:
        validator.validate(data_with_extra)
        print("✗ Should have failed on extra field")
        return False
    except ValidationError as e:
        print(f"✓ Extra field detected: {e}")
        return True


def run_all_tests():
    """Run all validation tests."""
    print("="*60)
    print("VALIDATION MODULE TESTS")
    print("="*60)
    
    if JSONSCHEMA_AVAILABLE:
        print("✓ jsonschema library available - full validation")
    else:
        print("⚠ jsonschema library not available - basic validation only")
    
    tests = [
        ("Basic Validation", test_basic_validation),
        ("Missing Required Fields", test_missing_required_fields),
        ("Type Mismatch", test_type_mismatch),
        ("Nullable Fields", test_nullable_fields),
        ("List Validation", test_list_validation),
        ("Dataclass Validation", test_dataclass_validation),
        ("Common Schemas", test_common_schemas),
        ("Strict vs Non-Strict", test_strict_vs_non_strict),
        ("Convenience Function", test_convenience_function),
        ("Empty Data", test_empty_data),
        ("Extra Fields", test_extra_fields),
    ]
    
    passed = 0
    failed = 0
    
    for name, test_func in tests:
        try:
            if test_func():
                passed += 1
            else:
                failed += 1
        except Exception as e:
            print(f"✗ Test '{name}' raised exception: {e}")
            import traceback
            traceback.print_exc()
            failed += 1
    
    print("\n" + "="*60)
    print(f"RESULTS: {passed} passed, {failed} failed")
    print("="*60)
    
    return failed == 0


if __name__ == "__main__":
    success = run_all_tests()
    sys.exit(0 if success else 1)

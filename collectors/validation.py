"""
Schema Validation Module

Provides JSON schema validation for data collectors to ensure data quality
and consistency. Supports custom schemas and common validation patterns.

Features:
- JSON Schema validation (Draft 7)
- Custom field validators
- Detailed validation error reporting
- Schema registry for common data types

Example Usage:
    ```python
    from collectors.validation import SchemaValidator, ValidationError
    
    # Define a schema
    schema = {
        "type": "object",
        "required": ["title", "link"],
        "properties": {
            "title": {"type": "string", "minLength": 1},
            "link": {"type": "string", "format": "uri"},
            "published": {"type": ["string", "null"]}
        }
    }
    
    validator = SchemaValidator(schema)
    
    # Validate data
    try:
        validator.validate(data)
        print("Data is valid!")
    except ValidationError as e:
        print(f"Validation failed: {e}")
    ```
"""

import hashlib
import json
import logging
from dataclasses import asdict, dataclass, is_dataclass
from typing import Any, Dict, List, Optional, Union

# jsonschema is optional but recommended
try:
    import jsonschema
    from jsonschema import Draft7Validator, ValidationError as JSONSchemaValidationError
    JSONSCHEMA_AVAILABLE = True
except ImportError:
    JSONSCHEMA_AVAILABLE = False
    jsonschema = None
    Draft7Validator = None
    JSONSchemaValidationError = None

from collectors.utils import CollectorError

logger = logging.getLogger(__name__)


class ValidationError(CollectorError):
    """Raised when data validation fails."""
    
    def __init__(
        self,
        message: str,
        errors: Optional[List[str]] = None,
        failed_item: Optional[Dict] = None
    ):
        self.errors = errors or []
        self.failed_item = failed_item
        super().__init__(message)


class SchemaValidator:
    """
    JSON Schema validator for data collectors.
    
    Validates data against JSON Schema (Draft 7) specifications.
    Falls back to basic validation if jsonschema library is not available.
    
    Attributes:
        schema: JSON Schema definition
        strict: If True, fails on any validation error. If False, logs warnings.
    """
    
    def __init__(self, schema: Dict[str, Any], strict: bool = True):
        """
        Initialize schema validator.
        
        Args:
            schema: JSON Schema definition (Draft 7)
            strict: If True, raises ValidationError on failure. If False, logs warning.
        """
        self.schema = schema
        self.strict = strict
        
        if JSONSCHEMA_AVAILABLE:
            # Validate the schema itself
            try:
                Draft7Validator.check_schema(schema)
                self.validator = Draft7Validator(schema)
            except Exception as e:
                raise ValidationError(f"Invalid JSON schema definition: {e}") from e
        else:
            self.validator = None
            logger.warning(
                "jsonschema library not available. Install with: pip install jsonschema. "
                "Falling back to basic validation."
            )
    
    def validate(self, data: Union[Dict, List[Dict]]) -> bool:
        """
        Validate data against the schema.
        
        Args:
            data: Single dict or list of dicts to validate
            
        Returns:
            True if validation succeeds
            
        Raises:
            ValidationError: If validation fails and strict=True
        """
        # Handle list of items
        if isinstance(data, list):
            errors = []
            for i, item in enumerate(data):
                try:
                    self._validate_single(item)
                except ValidationError as e:
                    errors.append(f"Item {i}: {e}")
            
            if errors:
                error_msg = f"Validation failed for {len(errors)} items:\n" + "\n".join(errors[:5])
                if len(errors) > 5:
                    error_msg += f"\n... and {len(errors) - 5} more errors"
                
                if self.strict:
                    raise ValidationError(error_msg, errors=errors)
                else:
                    logger.warning(error_msg)
                    return False
            return True
        
        # Handle single item
        else:
            try:
                self._validate_single(data)
                return True
            except ValidationError as e:
                if self.strict:
                    raise
                else:
                    logger.warning(str(e))
                    return False
    
    def _validate_single(self, item: Dict) -> None:
        """
        Validate a single item against the schema.
        
        Args:
            item: Dictionary to validate
            
        Raises:
            ValidationError: If validation fails
        """
        # Convert dataclass to dict if needed
        if is_dataclass(item):
            item = asdict(item)
        
        if not isinstance(item, dict):
            raise ValidationError(
                f"Expected dict or dataclass, got {type(item).__name__}",
                failed_item=item
            )
        
        if JSONSCHEMA_AVAILABLE and self.validator:
            self._validate_with_jsonschema(item)
        else:
            self._validate_basic(item)
    
    def _validate_with_jsonschema(self, item: Dict) -> None:
        """Validate using jsonschema library."""
        errors = list(self.validator.iter_errors(item))
        
        if errors:
            error_messages = []
            for error in errors[:5]:  # Limit to first 5 errors
                path = ".".join(str(p) for p in error.path) if error.path else "root"
                error_messages.append(f"  - {path}: {error.message}")
            
            error_msg = f"Schema validation failed:\n" + "\n".join(error_messages)
            if len(errors) > 5:
                error_msg += f"\n  ... and {len(errors) - 5} more errors"
            
            raise ValidationError(error_msg, errors=[e.message for e in errors], failed_item=item)
    
    def _validate_basic(self, item: Dict) -> None:
        """
        Basic validation without jsonschema library.
        
        Only validates required fields and basic types.
        """
        # Check required fields
        required = self.schema.get("required", [])
        missing = [field for field in required if field not in item]
        
        if missing:
            raise ValidationError(
                f"Missing required fields: {', '.join(missing)}",
                errors=missing,
                failed_item=item
            )
        
        # Basic type checking for defined properties
        properties = self.schema.get("properties", {})
        type_errors = []
        
        for field, field_schema in properties.items():
            if field not in item:
                continue
            
            value = item[field]
            expected_type = field_schema.get("type")
            
            if expected_type and not self._check_basic_type(value, expected_type):
                type_errors.append(f"{field}: expected {expected_type}, got {type(value).__name__}")
        
        if type_errors:
            raise ValidationError(
                f"Type validation failed:\n  - " + "\n  - ".join(type_errors),
                errors=type_errors,
                failed_item=item
            )
    
    def _check_basic_type(self, value: Any, expected_type: Union[str, List[str]]) -> bool:
        """Basic type checking for common JSON types."""
        # Handle array of allowed types (e.g., ["string", "null"])
        if isinstance(expected_type, list):
            return any(self._check_basic_type(value, t) for t in expected_type)
        
        type_map = {
            "string": str,
            "number": (int, float),
            "integer": int,
            "boolean": bool,
            "array": list,
            "object": dict,
            "null": type(None)
        }
        
        expected_python_type = type_map.get(expected_type)
        if expected_python_type is None:
            return True  # Unknown type, skip check
        
        return isinstance(value, expected_python_type)


# Common schema definitions for reuse
COMMON_SCHEMAS = {
    "rss_item": {
        "type": "object",
        "required": ["title", "link", "feed_url"],
        "properties": {
            "title": {"type": "string", "minLength": 1},
            "link": {"type": "string", "format": "uri"},
            "published": {"type": ["string", "null"]},
            "summary": {"type": ["string", "null"]},
            "author": {"type": ["string", "null"]},
            "feed_title": {"type": "string"},
            "feed_url": {"type": "string", "format": "uri"},
            "fetched_at": {"type": "string"}
        }
    },
    "github_issue": {
        "type": "object",
        "required": ["id", "title", "url", "state"],
        "properties": {
            "id": {"type": "integer"},
            "title": {"type": "string", "minLength": 1},
            "url": {"type": "string", "format": "uri"},
            "state": {"type": "string", "enum": ["open", "closed"]},
            "created_at": {"type": "string"},
            "updated_at": {"type": "string"},
            "author": {"type": ["string", "null"]},
            "labels": {"type": "array", "items": {"type": "string"}}
        }
    },
    "hn_item": {
        "type": "object",
        "required": ["id", "title", "url"],
        "properties": {
            "id": {"type": "integer"},
            "title": {"type": "string", "minLength": 1},
            "url": {"type": "string", "format": "uri"},
            "score": {"type": ["integer", "null"]},
            "author": {"type": ["string", "null"]},
            "time": {"type": ["integer", "string"]},
            "descendants": {"type": ["integer", "null"]}
        }
    }
}


def get_schema(schema_name: str) -> Optional[Dict[str, Any]]:
    """
    Get a common schema definition by name.
    
    Args:
        schema_name: Name of the schema (e.g., "rss_item", "github_issue")
        
    Returns:
        Schema definition dict, or None if not found
    """
    return COMMON_SCHEMAS.get(schema_name)


def validate_data(
    data: Union[Dict, List[Dict]],
    schema: Union[str, Dict[str, Any]],
    strict: bool = True
) -> bool:
    """
    Convenience function to validate data against a schema.
    
    Args:
        data: Data to validate (single dict or list of dicts)
        schema: Schema definition (dict) or schema name (str) from COMMON_SCHEMAS
        strict: If True, raises ValidationError on failure
        
    Returns:
        True if validation succeeds
        
    Raises:
        ValidationError: If validation fails and strict=True
    """
    # Resolve schema name to definition
    if isinstance(schema, str):
        schema_def = get_schema(schema)
        if schema_def is None:
            raise ValidationError(f"Unknown schema name: {schema}")
        schema = schema_def
    
    validator = SchemaValidator(schema, strict=strict)
    return validator.validate(data)

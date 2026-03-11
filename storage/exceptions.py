"""Custom exceptions for storage layer."""


class StorageError(Exception):
    """Base exception for storage-related errors."""
    pass


class DatabaseError(StorageError):
    """Raised for database operation errors."""
    pass


class IntegrityError(StorageError):
    """Raised when database integrity constraint is violated."""
    pass


class CheckpointError(StorageError):
    """Raised for checkpoint-related errors."""
    pass


class BackfillError(StorageError):
    """Raised for backfill operation errors."""
    pass

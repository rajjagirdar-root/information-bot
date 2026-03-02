"""
Base Collector Interface

Defines the standard interface that all collectors must implement.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional


@dataclass
class CollectionResult:
    """Standard result format for all collectors."""
    success: bool
    data: list[dict[str, Any]]
    error: Optional[str] = None
    collected_at: str = field(default_factory=lambda: datetime.utcnow().isoformat())
    metadata: dict[str, Any] = field(default_factory=dict)


class BaseCollector(ABC):
    """
    Abstract base class for all data collectors.
    
    All collectors must implement the collect() method which returns
    a CollectionResult with standardized format.
    """
    
    @abstractmethod
    def collect(self, **kwargs) -> CollectionResult:
        """
        Collect data from the source.
        
        Args:
            **kwargs: Collector-specific parameters
            
        Returns:
            CollectionResult with success status, data, and optional error
        """
        pass
    
    @property
    @abstractmethod
    def name(self) -> str:
        """Return the collector name."""
        pass

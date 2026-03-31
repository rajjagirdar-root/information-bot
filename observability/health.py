"""
Health Check System

Provides health check endpoints and status monitoring for the application.
Checks database connectivity, collector availability, and system resources.
"""

import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Dict, List, Optional, Callable
import threading


class HealthStatus(Enum):
    """Health status levels."""
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNHEALTHY = "unhealthy"


@dataclass
class HealthCheckResult:
    """Result of a single health check."""
    name: str
    status: HealthStatus
    message: str
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f") + "Z")
    duration_ms: Optional[float] = None
    details: Dict = field(default_factory=dict)


@dataclass
class SystemHealth:
    """Overall system health status."""
    status: HealthStatus
    timestamp: str
    uptime_seconds: float
    checks: List[HealthCheckResult]
    
    def to_dict(self) -> Dict:
        """Convert to dictionary for JSON serialization."""
        return {
            "status": self.status.value,
            "timestamp": self.timestamp,
            "uptime_seconds": self.uptime_seconds,
            "checks": [
                {
                    "name": check.name,
                    "status": check.status.value,
                    "message": check.message,
                    "duration_ms": check.duration_ms,
                    "details": check.details,
                }
                for check in self.checks
            ],
        }


class HealthCheck:
    """
    Health check system for monitoring application status.
    
    Provides:
    - Liveness checks (is the app running?)
    - Readiness checks (is the app ready to serve requests?)
    - Custom component checks
    
    Example:
        health = HealthCheck()
        
        # Register custom checks
        def check_database():
            try:
                # Test DB connection
                return HealthCheckResult(
                    name="database",
                    status=HealthStatus.HEALTHY,
                    message="Database connection OK"
                )
            except Exception as e:
                return HealthCheckResult(
                    name="database",
                    status=HealthStatus.UNHEALTHY,
                    message=f"Database error: {e}"
                )
        
        health.register_check("database", check_database)
        
        # Check health
        status = health.check_health()
        print(status.to_dict())
    """
    
    def __init__(self):
        self._checks: Dict[str, Callable[[], HealthCheckResult]] = {}
        self._lock = threading.Lock()
        self.start_time = time.time()
    
    def register_check(self, name: str, check_fn: Callable[[], HealthCheckResult]) -> None:
        """
        Register a health check function.
        
        Args:
            name: Unique name for this check
            check_fn: Function that returns HealthCheckResult
        """
        with self._lock:
            self._checks[name] = check_fn
    
    def unregister_check(self, name: str) -> None:
        """Unregister a health check."""
        with self._lock:
            self._checks.pop(name, None)
    
    def check_health(self, include_checks: Optional[List[str]] = None) -> SystemHealth:
        """
        Run all health checks and return overall status.
        
        Args:
            include_checks: Optional list of check names to run. If None, runs all.
        
        Returns:
            SystemHealth with aggregated status
        """
        checks_to_run = include_checks or list(self._checks.keys())
        results: List[HealthCheckResult] = []
        
        for name in checks_to_run:
            check_fn = self._checks.get(name)
            if not check_fn:
                continue
            
            start = time.time()
            try:
                result = check_fn()
                result.duration_ms = (time.time() - start) * 1000
                results.append(result)
            except Exception as e:
                results.append(
                    HealthCheckResult(
                        name=name,
                        status=HealthStatus.UNHEALTHY,
                        message=f"Check failed: {str(e)}",
                        duration_ms=(time.time() - start) * 1000,
                    )
                )
        
        # Determine overall status
        if all(r.status == HealthStatus.HEALTHY for r in results):
            overall_status = HealthStatus.HEALTHY
        elif any(r.status == HealthStatus.UNHEALTHY for r in results):
            overall_status = HealthStatus.UNHEALTHY
        else:
            overall_status = HealthStatus.DEGRADED
        
        return SystemHealth(
            status=overall_status,
            timestamp=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f") + "Z",
            uptime_seconds=time.time() - self.start_time,
            checks=results,
        )
    
    def liveness(self) -> HealthCheckResult:
        """
        Basic liveness check - is the application running?
        
        Returns:
            Always returns HEALTHY (if code is executing)
        """
        return HealthCheckResult(
            name="liveness",
            status=HealthStatus.HEALTHY,
            message="Application is running",
            details={"uptime_seconds": time.time() - self.start_time},
        )
    
    def readiness(self) -> SystemHealth:
        """
        Readiness check - is the application ready to serve requests?
        
        Runs all registered checks to determine readiness.
        
        Returns:
            SystemHealth with all check results
        """
        return self.check_health()


# Global health checker instance
_health_checker: Optional[HealthCheck] = None
_health_lock = threading.Lock()


def get_health_checker() -> HealthCheck:
    """Get the global health checker instance (singleton)."""
    global _health_checker
    if _health_checker is None:
        with _health_lock:
            if _health_checker is None:
                _health_checker = HealthCheck()
    return _health_checker


def register_default_checks(health: HealthCheck) -> None:
    """
    Register default health checks.
    
    Args:
        health: HealthCheck instance to register checks with
    """
    # System resources check
    def check_system():
        try:
            import psutil
            cpu_percent = psutil.cpu_percent(interval=0.1)
            memory = psutil.virtual_memory()
            
            # Consider system degraded if CPU > 90% or memory > 90%
            if cpu_percent > 90 or memory.percent > 90:
                status = HealthStatus.DEGRADED
                message = f"High resource usage: CPU {cpu_percent}%, Memory {memory.percent}%"
            else:
                status = HealthStatus.HEALTHY
                message = "System resources OK"
            
            return HealthCheckResult(
                name="system",
                status=status,
                message=message,
                details={
                    "cpu_percent": cpu_percent,
                    "memory_percent": memory.percent,
                    "memory_available_mb": memory.available / 1024 / 1024,
                },
            )
        except ImportError:
            # psutil not available - skip check
            return HealthCheckResult(
                name="system",
                status=HealthStatus.HEALTHY,
                message="System check skipped (psutil not installed)",
            )
        except Exception as e:
            return HealthCheckResult(
                name="system",
                status=HealthStatus.DEGRADED,
                message=f"System check error: {e}",
            )
    
    health.register_check("system", check_system)

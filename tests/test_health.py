"""
Tests for health check system.

Validates:
- Health check registration and execution
- Status aggregation (healthy, degraded, unhealthy)
- Liveness and readiness checks
- Check timeout handling
"""

import time
from unittest.mock import MagicMock

import pytest

from observability.health import (
    HealthCheck,
    HealthCheckResult,
    HealthStatus,
    SystemHealth,
    get_health_checker,
    register_default_checks,
)


class TestHealthCheckResult:
    """Test health check result dataclass."""
    
    def test_creation(self):
        """Test creating a health check result."""
        result = HealthCheckResult(
            name="database",
            status=HealthStatus.HEALTHY,
            message="Database connection OK",
        )
        
        assert result.name == "database"
        assert result.status == HealthStatus.HEALTHY
        assert result.message == "Database connection OK"
        assert result.timestamp is not None
    
    def test_with_details(self):
        """Test result with additional details."""
        result = HealthCheckResult(
            name="system",
            status=HealthStatus.DEGRADED,
            message="High CPU usage",
            details={"cpu_percent": 95.0, "memory_percent": 50.0},
        )
        
        assert result.details["cpu_percent"] == 95.0
        assert result.details["memory_percent"] == 50.0


class TestSystemHealth:
    """Test system health aggregation."""
    
    def test_to_dict(self):
        """Test conversion to dictionary."""
        health = SystemHealth(
            status=HealthStatus.HEALTHY,
            timestamp="2024-01-01T00:00:00Z",
            uptime_seconds=100.0,
            checks=[
                HealthCheckResult(
                    name="database",
                    status=HealthStatus.HEALTHY,
                    message="OK",
                )
            ],
        )
        
        result = health.to_dict()
        
        assert result["status"] == "healthy"
        assert result["uptime_seconds"] == 100.0
        assert len(result["checks"]) == 1
        assert result["checks"][0]["name"] == "database"


class TestHealthCheck:
    """Test health check system."""
    
    def test_register_check(self):
        """Test registering a health check."""
        health = HealthCheck()
        
        def test_check():
            return HealthCheckResult(
                name="test",
                status=HealthStatus.HEALTHY,
                message="OK",
            )
        
        health.register_check("test", test_check)
        
        # Check should be registered
        result = health.check_health()
        assert len(result.checks) == 1
        assert result.checks[0].name == "test"
    
    def test_unregister_check(self):
        """Test unregistering a health check."""
        health = HealthCheck()
        
        def test_check():
            return HealthCheckResult(
                name="test",
                status=HealthStatus.HEALTHY,
                message="OK",
            )
        
        health.register_check("test", test_check)
        health.unregister_check("test")
        
        result = health.check_health()
        assert len(result.checks) == 0
    
    def test_check_execution(self):
        """Test that checks are executed."""
        health = HealthCheck()
        
        mock_check = MagicMock(
            return_value=HealthCheckResult(
                name="test",
                status=HealthStatus.HEALTHY,
                message="OK",
            )
        )
        
        health.register_check("test", mock_check)
        health.check_health()
        
        # Check should have been called
        mock_check.assert_called_once()
    
    def test_overall_healthy_status(self):
        """Test that all healthy checks result in healthy status."""
        health = HealthCheck()
        
        def check1():
            return HealthCheckResult(
                name="check1",
                status=HealthStatus.HEALTHY,
                message="OK",
            )
        
        def check2():
            return HealthCheckResult(
                name="check2",
                status=HealthStatus.HEALTHY,
                message="OK",
            )
        
        health.register_check("check1", check1)
        health.register_check("check2", check2)
        
        result = health.check_health()
        assert result.status == HealthStatus.HEALTHY
    
    def test_overall_unhealthy_status(self):
        """Test that any unhealthy check results in unhealthy status."""
        health = HealthCheck()
        
        def check1():
            return HealthCheckResult(
                name="check1",
                status=HealthStatus.HEALTHY,
                message="OK",
            )
        
        def check2():
            return HealthCheckResult(
                name="check2",
                status=HealthStatus.UNHEALTHY,
                message="Failed",
            )
        
        health.register_check("check1", check1)
        health.register_check("check2", check2)
        
        result = health.check_health()
        assert result.status == HealthStatus.UNHEALTHY
    
    def test_overall_degraded_status(self):
        """Test degraded status with no unhealthy checks."""
        health = HealthCheck()
        
        def check1():
            return HealthCheckResult(
                name="check1",
                status=HealthStatus.HEALTHY,
                message="OK",
            )
        
        def check2():
            return HealthCheckResult(
                name="check2",
                status=HealthStatus.DEGRADED,
                message="Slow",
            )
        
        health.register_check("check1", check1)
        health.register_check("check2", check2)
        
        result = health.check_health()
        assert result.status == HealthStatus.DEGRADED
    
    def test_check_exception_handling(self):
        """Test that exceptions in checks are handled."""
        health = HealthCheck()
        
        def failing_check():
            raise ValueError("Check failed")
        
        health.register_check("failing", failing_check)
        
        result = health.check_health()
        
        # Should have one check result with unhealthy status
        assert len(result.checks) == 1
        assert result.checks[0].status == HealthStatus.UNHEALTHY
        assert "Check failed" in result.checks[0].message
    
    def test_duration_tracking(self):
        """Test that check duration is tracked."""
        health = HealthCheck()
        
        def slow_check():
            time.sleep(0.1)
            return HealthCheckResult(
                name="slow",
                status=HealthStatus.HEALTHY,
                message="OK",
            )
        
        health.register_check("slow", slow_check)
        
        result = health.check_health()
        
        # Duration should be set and >= 100ms
        assert result.checks[0].duration_ms is not None
        assert result.checks[0].duration_ms >= 100
    
    def test_selective_checks(self):
        """Test running only specific checks."""
        health = HealthCheck()
        
        def check1():
            return HealthCheckResult(
                name="check1",
                status=HealthStatus.HEALTHY,
                message="OK",
            )
        
        def check2():
            return HealthCheckResult(
                name="check2",
                status=HealthStatus.HEALTHY,
                message="OK",
            )
        
        health.register_check("check1", check1)
        health.register_check("check2", check2)
        
        # Run only check1
        result = health.check_health(include_checks=["check1"])
        
        assert len(result.checks) == 1
        assert result.checks[0].name == "check1"
    
    def test_liveness(self):
        """Test liveness check."""
        health = HealthCheck()
        
        result = health.liveness()
        
        assert result.name == "liveness"
        assert result.status == HealthStatus.HEALTHY
        assert "running" in result.message.lower()
    
    def test_readiness(self):
        """Test readiness check."""
        health = HealthCheck()
        
        def ready_check():
            return HealthCheckResult(
                name="ready",
                status=HealthStatus.HEALTHY,
                message="OK",
            )
        
        health.register_check("ready", ready_check)
        
        result = health.readiness()
        
        # Should be a SystemHealth object
        assert isinstance(result, SystemHealth)
        assert len(result.checks) == 1


class TestGetHealthChecker:
    """Test global health checker singleton."""
    
    def test_singleton(self):
        """Test that get_health_checker returns singleton."""
        checker1 = get_health_checker()
        checker2 = get_health_checker()
        
        assert checker1 is checker2
    
    def test_state_persistence(self):
        """Test that registered checks persist."""
        checker = get_health_checker()
        
        # Clean up any existing test checks first
        checker.unregister_check("test_persist_unique")
        
        def test_check():
            return HealthCheckResult(
                name="test_persist_unique",
                status=HealthStatus.HEALTHY,
                message="OK",
            )
        
        checker.register_check("test_persist_unique", test_check)
        
        # Get the checker again to verify persistence
        checker2 = get_health_checker()
        assert checker is checker2  # Same instance
        
        result = checker2.check_health(include_checks=["test_persist_unique"])
        
        assert len(result.checks) == 1
        assert result.checks[0].name == "test_persist_unique"
        
        # Clean up
        checker.unregister_check("test_persist_unique")


class TestRegisterDefaultChecks:
    """Test default health checks registration."""
    
    def test_system_check_registration(self):
        """Test that system check is registered."""
        health = HealthCheck()
        register_default_checks(health)
        
        result = health.check_health(include_checks=["system"])
        
        # Should have system check
        assert len(result.checks) == 1
        assert result.checks[0].name == "system"

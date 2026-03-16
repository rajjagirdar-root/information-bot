#!/usr/bin/env python3
"""
Health Check Example

Demonstrates how to set up and use health checks for monitoring application status.
"""

import json
import random
import sys
import time
from pathlib import Path

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from observability.health import (
    HealthCheck,
    HealthCheckResult,
    HealthStatus,
    get_health_checker,
    register_default_checks,
)


def check_database() -> HealthCheckResult:
    """Example database health check."""
    try:
        # Simulate database check
        time.sleep(0.01)
        
        # Randomly fail 10% of the time
        if random.random() < 0.1:
            return HealthCheckResult(
                name="database",
                status=HealthStatus.UNHEALTHY,
                message="Database connection failed",
                details={"error": "Connection timeout"}
            )
        
        return HealthCheckResult(
            name="database",
            status=HealthStatus.HEALTHY,
            message="Database connection OK",
            details={
                "connections": 5,
                "max_connections": 100,
                "response_time_ms": 10
            }
        )
    except Exception as e:
        return HealthCheckResult(
            name="database",
            status=HealthStatus.UNHEALTHY,
            message=f"Database check failed: {e}"
        )


def check_external_api() -> HealthCheckResult:
    """Example external API health check."""
    try:
        # Simulate API check
        time.sleep(0.02)
        latency_ms = random.uniform(100, 2000)
        
        if latency_ms > 1500:
            return HealthCheckResult(
                name="external_api",
                status=HealthStatus.DEGRADED,
                message="API responding but slow",
                details={"latency_ms": latency_ms}
            )
        
        return HealthCheckResult(
            name="external_api",
            status=HealthStatus.HEALTHY,
            message="API responding normally",
            details={"latency_ms": latency_ms}
        )
    except Exception as e:
        return HealthCheckResult(
            name="external_api",
            status=HealthStatus.UNHEALTHY,
            message=f"API check failed: {e}"
        )


def check_disk_space() -> HealthCheckResult:
    """Example disk space health check."""
    try:
        # Simulate disk check
        used_percent = random.uniform(30, 95)
        
        if used_percent > 90:
            return HealthCheckResult(
                name="disk_space",
                status=HealthStatus.UNHEALTHY,
                message="Disk space critically low",
                details={"used_percent": used_percent}
            )
        elif used_percent > 80:
            return HealthCheckResult(
                name="disk_space",
                status=HealthStatus.DEGRADED,
                message="Disk space running low",
                details={"used_percent": used_percent}
            )
        
        return HealthCheckResult(
            name="disk_space",
            status=HealthStatus.HEALTHY,
            message="Disk space OK",
            details={"used_percent": used_percent}
        )
    except Exception as e:
        return HealthCheckResult(
            name="disk_space",
            status=HealthStatus.UNHEALTHY,
            message=f"Disk check failed: {e}"
        )


def main():
    print("=" * 60)
    print("Health Check Example")
    print("=" * 60)
    
    # Get health checker instance
    health = get_health_checker()
    
    print("\n1. Liveness check (is application running?):")
    liveness = health.liveness()
    print(f"   Status: {liveness.status.value}")
    print(f"   Message: {liveness.message}")
    print(f"   Details: {liveness.details}")
    
    print("\n2. Registering custom health checks:")
    health.register_check("database", check_database)
    health.register_check("external_api", check_external_api)
    health.register_check("disk_space", check_disk_space)
    print("   ✓ Registered 3 custom checks")
    
    print("\n3. Registering default system checks:")
    register_default_checks(health)
    print("   ✓ Registered default system checks")
    
    print("\n4. Running all health checks:")
    system_health = health.check_health()
    print(f"   Overall status: {system_health.status.value}")
    print(f"   Uptime: {system_health.uptime_seconds:.2f}s")
    print(f"   Total checks: {len(system_health.checks)}")
    
    print("\n5. Individual check results:")
    for check in system_health.checks:
        status_symbol = {
            "healthy": "✓",
            "degraded": "⚠",
            "unhealthy": "✗"
        }.get(check.status.value, "?")
        
        print(f"   {status_symbol} {check.name}: {check.status.value}")
        print(f"      Message: {check.message}")
        if check.duration_ms:
            print(f"      Duration: {check.duration_ms:.2f}ms")
        if check.details:
            print(f"      Details: {check.details}")
    
    print("\n6. Readiness check (is application ready to serve?):")
    readiness = health.readiness()
    print(f"   Status: {readiness.status.value}")
    print(f"   Ready: {'Yes' if readiness.status == HealthStatus.HEALTHY else 'No'}")
    
    print("\n7. JSON output (for HTTP endpoints):")
    health_dict = system_health.to_dict()
    print("   " + json.dumps(health_dict, indent=2)[:500] + "...")
    
    print("\n8. Running selective checks:")
    partial_health = health.check_health(include_checks=["database", "disk_space"])
    print(f"   Ran {len(partial_health.checks)} checks:")
    for check in partial_health.checks:
        print(f"   - {check.name}: {check.status.value}")
    
    print("\n9. Simulating health check over time:")
    print("   Running 10 checks...")
    statuses = {"healthy": 0, "degraded": 0, "unhealthy": 0}
    
    for i in range(10):
        result = health.check_health()
        statuses[result.status.value] += 1
        time.sleep(0.1)
    
    print(f"   Results:")
    print(f"   - Healthy: {statuses['healthy']}")
    print(f"   - Degraded: {statuses['degraded']}")
    print(f"   - Unhealthy: {statuses['unhealthy']}")
    
    print("\n10. Unregistering a check:")
    health.unregister_check("external_api")
    result = health.check_health()
    print(f"   Checks after unregister: {len(result.checks)}")
    
    print("\n" + "=" * 60)
    print("✓ Example completed")
    print("=" * 60)
    
    # Show HTTP endpoint simulation
    print("\nHTTP Endpoint Simulation:")
    print("-" * 60)
    print("GET /health/live")
    print(f"Status: 200 OK")
    print(json.dumps({
        "status": liveness.status.value,
        "message": liveness.message
    }, indent=2))
    
    print("\nGET /health/ready")
    status_code = 200 if system_health.status == HealthStatus.HEALTHY else 503
    print(f"Status: {status_code}")
    print(json.dumps(system_health.to_dict(), indent=2)[:300] + "...")


if __name__ == "__main__":
    main()

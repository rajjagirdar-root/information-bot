#!/usr/bin/env python3
"""
Integration Example

Demonstrates full integration of observability features with collectors.
"""

import sys
import time
from pathlib import Path

# Add parent directory to path to import collectors
sys.path.insert(0, str(Path(__file__).parent.parent))

from collectors.rss import RSSCollector
from observability import (
    configure_logging,
    get_logger,
    get_metrics_collector,
    get_health_checker,
)
from observability.health import HealthCheckResult, HealthStatus, register_default_checks


def setup_observability():
    """Configure all observability features."""
    # 1. Configure structured logging
    configure_logging(
        level="INFO",
        json_format=True,
        log_file=None  # Set to "logs/app.log" for file output
    )
    
    # 2. Set up metrics collector
    metrics = get_metrics_collector()
    
    # 3. Set up health checks
    health = get_health_checker()
    register_default_checks(health)
    
    # Register custom collector health check
    def check_collectors():
        metrics = get_metrics_collector()
        active = metrics.gauge("active_collectors").get()
        
        # Check if we have recent successful runs
        success_counter = metrics.counter(
            "collector_runs_total",
            labels={"status": "success"}
        )
        total_success = success_counter.get()
        
        if active > 0:
            return HealthCheckResult(
                name="collectors",
                status=HealthStatus.HEALTHY,
                message="Collectors running",
                details={
                    "active": int(active),
                    "total_success": total_success
                }
            )
        elif total_success > 0:
            return HealthCheckResult(
                name="collectors",
                status=HealthStatus.HEALTHY,
                message="Collectors idle but functional",
                details={"total_success": total_success}
            )
        else:
            return HealthCheckResult(
                name="collectors",
                status=HealthStatus.DEGRADED,
                message="No successful runs yet"
            )
    
    health.register_check("collectors", check_collectors)
    
    return metrics, health


def run_collector_with_observability(feed_url: str, limit: int = 5):
    """Run collector with full observability instrumentation."""
    logger = get_logger(
        __name__,
        collector="RSSCollector",
        source=feed_url
    )
    metrics = get_metrics_collector()
    
    # Track that we're starting a run
    logger.info("Starting collector run", extra={
        "feed_url": feed_url,
        "limit": limit
    })
    
    # Track active collectors
    metrics.gauge("active_collectors").inc()
    
    # Track run start
    start_time = time.time()
    
    try:
        # Create and run collector
        collector = RSSCollector(
            feed_url=feed_url,
            limit=limit,
            metadata={"source": "integration_example"}
        )
        
        result = collector.run()
        
        # Calculate duration
        duration_seconds = time.time() - start_time
        
        # Record metrics
        if result.status == "success":
            # Track successful run
            metrics.counter(
                "collector_runs_total",
                labels={"collector": "rss", "status": "success"}
            ).inc()
            
            # Track items collected
            if result.count:
                metrics.counter(
                    "items_collected_total",
                    labels={"collector": "rss"}
                ).inc(result.count)
                
                metrics.histogram(
                    "items_per_run",
                    labels={"collector": "rss"}
                ).observe(result.count)
            
            # Log success
            logger.info("Collector run completed", extra={
                "status": "success",
                "duration_seconds": duration_seconds,
                "item_count": result.count
            })
        else:
            # Track failed run
            metrics.counter(
                "collector_runs_total",
                labels={"collector": "rss", "status": "error"}
            ).inc()
            
            # Log error
            logger.error("Collector run failed", extra={
                "status": "error",
                "duration_seconds": duration_seconds,
                "error": result.error,
                "error_type": result.error_type
            })
        
        # Record duration
        metrics.histogram(
            "collector_duration_seconds",
            labels={"collector": "rss"}
        ).observe(duration_seconds)
        
        return result
        
    except Exception as e:
        # Track exception
        metrics.counter(
            "collector_runs_total",
            labels={"collector": "rss", "status": "error"}
        ).inc()
        
        logger.error("Collector run exception", extra={
            "error": str(e)
        }, exc_info=True)
        
        raise
    
    finally:
        # Always decrement active collectors
        metrics.gauge("active_collectors").dec()


def display_status():
    """Display current system status."""
    print("\n" + "=" * 60)
    print("SYSTEM STATUS")
    print("=" * 60)
    
    # Health status
    health = get_health_checker()
    system_health = health.check_health()
    
    print(f"\nHealth: {system_health.status.value.upper()}")
    print(f"Uptime: {system_health.uptime_seconds:.2f}s")
    print("\nComponent Status:")
    for check in system_health.checks:
        status_symbol = {
            "healthy": "✓",
            "degraded": "⚠",
            "unhealthy": "✗"
        }.get(check.status.value, "?")
        print(f"  {status_symbol} {check.name}: {check.message}")
    
    # Metrics summary
    metrics = get_metrics_collector()
    all_metrics = metrics.get_all_metrics()
    
    print("\nMetrics Summary:")
    
    # Find relevant counters
    for key, data in all_metrics["counters"].items():
        if "collector_runs_total" in key:
            labels_str = ", ".join(f"{k}={v}" for k, v in data["labels"].items())
            print(f"  Runs ({labels_str}): {data['value']}")
    
    for key, data in all_metrics["counters"].items():
        if "items_collected_total" in key:
            print(f"  Items collected: {data['value']}")
    
    # Gauges
    for key, data in all_metrics["gauges"].items():
        if "active_collectors" in key:
            print(f"  Active collectors: {int(data['value'])}")
    
    # Histograms
    for key, data in all_metrics["histograms"].items():
        if "collector_duration_seconds" in key:
            summary = data["summary"]
            if summary["count"] > 0:
                print(f"  Duration stats:")
                print(f"    Average: {summary['avg']:.2f}s")
                print(f"    P95: {summary['p95']:.2f}s")
    
    print("=" * 60)


def main():
    print("=" * 60)
    print("OBSERVABILITY INTEGRATION EXAMPLE")
    print("=" * 60)
    
    print("\n1. Setting up observability...")
    metrics, health = setup_observability()
    print("   ✓ Logging configured")
    print("   ✓ Metrics collector initialized")
    print("   ✓ Health checks registered")
    
    print("\n2. Initial health check...")
    initial_health = health.check_health()
    print(f"   Status: {initial_health.status.value}")
    
    print("\n3. Running collectors with observability...")
    
    # Test feed URLs
    feeds = [
        "https://hnrss.org/frontpage",
    ]
    
    for i, feed_url in enumerate(feeds, 1):
        print(f"\n   Run {i}: {feed_url}")
        try:
            result = run_collector_with_observability(feed_url, limit=5)
            if result.status == "success":
                print(f"      ✓ Success: collected {result.count} items")
            else:
                print(f"      ✗ Failed: {result.error}")
        except Exception as e:
            print(f"      ✗ Exception: {e}")
        
        time.sleep(0.5)  # Brief pause between runs
    
    print("\n4. Displaying system status...")
    display_status()
    
    print("\n5. Exporting metrics...")
    
    # JSON export
    all_metrics = metrics.get_all_metrics()
    print(f"   Metrics snapshot: {len(all_metrics['counters'])} counters, "
          f"{len(all_metrics['gauges'])} gauges, "
          f"{len(all_metrics['histograms'])} histograms")
    
    # Prometheus export
    prometheus_text = metrics.export_prometheus()
    lines = prometheus_text.split('\n')
    print(f"   Prometheus format: {len(lines)} lines")
    print("\n   Sample Prometheus output:")
    for line in lines[:5]:
        print(f"      {line}")
    print("      ...")
    
    print("\n6. Final health check...")
    final_health = health.readiness()
    print(f"   Overall status: {final_health.status.value}")
    print(f"   Ready to serve: {'Yes' if final_health.status == HealthStatus.HEALTHY else 'No'}")
    
    print("\n" + "=" * 60)
    print("✓ Integration example completed")
    print("=" * 60)
    
    print("\nKey Takeaways:")
    print("  1. All logs are structured JSON (machine-parsable)")
    print("  2. Metrics track runs, items, durations, errors")
    print("  3. Health checks provide /health/live and /health/ready endpoints")
    print("  4. Full observability with minimal code changes")
    print("  5. Production-ready monitoring and alerting")


if __name__ == "__main__":
    main()

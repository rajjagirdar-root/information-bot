#!/usr/bin/env python3
"""
Metrics Example

Demonstrates how to use metrics collection for monitoring application performance.
"""

import json
import random
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from observability import get_metrics_collector


def simulate_collector_run(collector_name: str):
    """Simulate a collector run with metrics."""
    metrics = get_metrics_collector()
    
    # Track that we started a run
    metrics.gauge("active_collectors").inc()
    
    # Simulate fetch operation
    start = time.time()
    time.sleep(random.uniform(0.1, 2.0))  # Simulate work
    duration = time.time() - start
    
    # Record fetch duration
    metrics.histogram(
        "fetch_duration_seconds",
        labels={"collector": collector_name}
    ).observe(duration)
    
    # Simulate success or failure
    success = random.random() > 0.1  # 90% success rate
    status = "success" if success else "error"
    
    # Track run completion
    metrics.counter(
        "collector_runs_total",
        labels={"collector": collector_name, "status": status}
    ).inc()
    
    if success:
        # Track items collected
        item_count = random.randint(10, 100)
        metrics.counter(
            "items_collected_total",
            labels={"collector": collector_name}
        ).inc(item_count)
        
        metrics.histogram(
            "items_per_run",
            labels={"collector": collector_name}
        ).observe(item_count)
    
    # Track that we finished
    metrics.gauge("active_collectors").dec()
    
    return status, duration


def main():
    print("=" * 60)
    print("Metrics Collection Example")
    print("=" * 60)
    
    metrics = get_metrics_collector()
    
    print("\n1. Basic counter usage:")
    counter = metrics.counter("example_requests_total")
    counter.inc()
    counter.inc(5)
    print(f"   Counter value: {counter.get()}")
    
    print("\n2. Counter with labels:")
    counter_200 = metrics.counter("http_requests", labels={"status": "200"})
    counter_404 = metrics.counter("http_requests", labels={"status": "404"})
    counter_200.inc(100)
    counter_404.inc(10)
    print(f"   200 responses: {counter_200.get()}")
    print(f"   404 responses: {counter_404.get()}")
    
    print("\n3. Gauge usage:")
    gauge = metrics.gauge("queue_size")
    gauge.set(50)
    print(f"   Initial queue size: {gauge.get()}")
    gauge.inc(10)
    print(f"   After adding 10: {gauge.get()}")
    gauge.dec(5)
    print(f"   After removing 5: {gauge.get()}")
    
    print("\n4. Histogram usage:")
    hist = metrics.histogram("request_duration_seconds")
    for _ in range(100):
        hist.observe(random.uniform(0.1, 5.0))
    
    summary = hist.get_summary()
    print(f"   Observations: {summary['count']}")
    print(f"   Average: {summary['avg']:.2f}s")
    print(f"   P50: {summary['p50']:.2f}s")
    print(f"   P95: {summary['p95']:.2f}s")
    print(f"   P99: {summary['p99']:.2f}s")
    
    print("\n5. Simulating collector runs:")
    collectors = ["rss", "github", "hackernews"]
    
    with ThreadPoolExecutor(max_workers=5) as executor:
        futures = []
        for _ in range(20):
            collector = random.choice(collectors)
            futures.append(executor.submit(simulate_collector_run, collector))
        
        results = [f.result() for f in futures]
    
    print(f"   Completed {len(results)} collector runs")
    
    print("\n6. All metrics snapshot:")
    all_metrics = metrics.get_all_metrics()
    print(f"   Uptime: {all_metrics['metadata']['uptime_seconds']:.2f}s")
    print(f"   Total counters: {len(all_metrics['counters'])}")
    print(f"   Total gauges: {len(all_metrics['gauges'])}")
    print(f"   Total histograms: {len(all_metrics['histograms'])}")
    
    print("\n7. Prometheus format export:")
    print("   " + "-" * 50)
    prometheus_output = metrics.export_prometheus()
    # Show first 10 lines
    for line in prometheus_output.split('\n')[:10]:
        print(f"   {line}")
    print("   ...")
    
    print("\n8. JSON export (for custom dashboards):")
    print("   " + "-" * 50)
    # Show sample of JSON output
    json_output = json.dumps(all_metrics, indent=2)
    for line in json_output.split('\n')[:15]:
        print(f"   {line}")
    print("   ...")
    
    print("\n" + "=" * 60)
    print("✓ Example completed")
    print("=" * 60)
    
    # Show final statistics
    print("\nFinal Statistics:")
    for collector in collectors:
        success_counter = metrics.counter(
            "collector_runs_total",
            labels={"collector": collector, "status": "success"}
        )
        error_counter = metrics.counter(
            "collector_runs_total",
            labels={"collector": collector, "status": "error"}
        )
        print(f"  {collector}:")
        print(f"    Success: {success_counter.get()}")
        print(f"    Errors: {error_counter.get()}")


if __name__ == "__main__":
    main()

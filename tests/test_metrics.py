"""
Tests for metrics collection.

Validates:
- Thread-safe counter operations
- Gauge increment/decrement
- Histogram observations and statistics
- Prometheus export format
"""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from observability.metrics import (
    Counter,
    Gauge,
    Histogram,
    MetricsCollector,
    get_metrics_collector,
)


class TestCounter:
    """Test counter metric."""
    
    def test_basic_increment(self):
        """Test basic counter increment."""
        counter = Counter(name="test_counter")
        
        assert counter.get() == 0
        counter.inc()
        assert counter.get() == 1
        counter.inc(5)
        assert counter.get() == 6
    
    def test_thread_safety(self):
        """Test that counter is thread-safe."""
        counter = Counter(name="test_counter")
        
        def increment():
            for _ in range(100):
                counter.inc()
        
        # Run 10 threads incrementing 100 times each
        with ThreadPoolExecutor(max_workers=10) as executor:
            futures = [executor.submit(increment) for _ in range(10)]
            for future in futures:
                future.result()
        
        # Should have 1000 total increments
        assert counter.get() == 1000
    
    def test_reset(self):
        """Test counter reset."""
        counter = Counter(name="test_counter")
        counter.inc(10)
        assert counter.get() == 10
        
        counter.reset()
        assert counter.get() == 0
    
    def test_with_labels(self):
        """Test counter with labels."""
        counter = Counter(name="requests", labels={"method": "GET", "status": "200"})
        assert counter.labels["method"] == "GET"
        assert counter.labels["status"] == "200"


class TestGauge:
    """Test gauge metric."""
    
    def test_set_value(self):
        """Test setting gauge value."""
        gauge = Gauge(name="test_gauge")
        
        gauge.set(42.5)
        assert gauge.get() == 42.5
        
        gauge.set(10.0)
        assert gauge.get() == 10.0
    
    def test_increment_decrement(self):
        """Test gauge increment and decrement."""
        gauge = Gauge(name="test_gauge")
        
        gauge.inc(5.0)
        assert gauge.get() == 5.0
        
        gauge.inc(2.5)
        assert gauge.get() == 7.5
        
        gauge.dec(3.0)
        assert gauge.get() == 4.5
    
    def test_thread_safety(self):
        """Test that gauge is thread-safe."""
        gauge = Gauge(name="test_gauge")
        
        def modify():
            for _ in range(100):
                gauge.inc(1.0)
                gauge.dec(0.5)
        
        with ThreadPoolExecutor(max_workers=10) as executor:
            futures = [executor.submit(modify) for _ in range(10)]
            for future in futures:
                future.result()
        
        # Each thread: +100 -50 = +50, 10 threads = +500
        assert gauge.get() == 500.0


class TestHistogram:
    """Test histogram metric."""
    
    def test_basic_observation(self):
        """Test recording observations."""
        hist = Histogram(name="test_histogram")
        
        hist.observe(1.0)
        hist.observe(2.0)
        hist.observe(3.0)
        
        summary = hist.get_summary()
        assert summary["count"] == 3
        assert summary["sum"] == 6.0
        assert summary["min"] == 1.0
        assert summary["max"] == 3.0
        assert summary["avg"] == 2.0
    
    def test_percentiles(self):
        """Test percentile calculations."""
        hist = Histogram(name="test_histogram")
        
        # Add observations: 1, 2, 3, ..., 100
        for i in range(1, 101):
            hist.observe(float(i))
        
        summary = hist.get_summary()
        assert summary["count"] == 100
        # Percentiles are approximate due to rounding
        assert 49.0 <= summary["p50"] <= 51.0
        assert 94.0 <= summary["p95"] <= 96.0
        assert 98.0 <= summary["p99"] <= 100.0
    
    def test_empty_histogram(self):
        """Test histogram with no observations."""
        hist = Histogram(name="test_histogram")
        
        summary = hist.get_summary()
        assert summary["count"] == 0
        assert summary["sum"] == 0
    
    def test_thread_safety(self):
        """Test that histogram is thread-safe."""
        hist = Histogram(name="test_histogram")
        
        def observe():
            for i in range(100):
                hist.observe(float(i))
        
        with ThreadPoolExecutor(max_workers=10) as executor:
            futures = [executor.submit(observe) for _ in range(10)]
            for future in futures:
                future.result()
        
        summary = hist.get_summary()
        assert summary["count"] == 1000  # 10 threads * 100 observations


class TestMetricsCollector:
    """Test metrics collector."""
    
    def test_counter_creation(self):
        """Test creating and retrieving counters."""
        metrics = MetricsCollector()
        
        counter1 = metrics.counter("requests_total")
        counter1.inc()
        
        # Getting same counter should return same instance
        counter2 = metrics.counter("requests_total")
        assert counter2.get() == 1
    
    def test_counter_with_labels(self):
        """Test that counters with different labels are separate."""
        metrics = MetricsCollector()
        
        counter_200 = metrics.counter("requests", labels={"status": "200"})
        counter_404 = metrics.counter("requests", labels={"status": "404"})
        
        counter_200.inc(10)
        counter_404.inc(5)
        
        assert counter_200.get() == 10
        assert counter_404.get() == 5
    
    def test_gauge_creation(self):
        """Test creating and retrieving gauges."""
        metrics = MetricsCollector()
        
        gauge = metrics.gauge("active_collectors")
        gauge.set(3)
        
        assert metrics.gauge("active_collectors").get() == 3
    
    def test_histogram_creation(self):
        """Test creating and retrieving histograms."""
        metrics = MetricsCollector()
        
        hist = metrics.histogram("request_duration")
        hist.observe(1.5)
        
        summary = metrics.histogram("request_duration").get_summary()
        assert summary["count"] == 1
    
    def test_get_all_metrics(self):
        """Test retrieving all metrics snapshot."""
        metrics = MetricsCollector()
        
        metrics.counter("requests").inc(10)
        metrics.gauge("active").set(3)
        metrics.histogram("duration").observe(1.5)
        
        all_metrics = metrics.get_all_metrics()
        
        assert "metadata" in all_metrics
        assert "counters" in all_metrics
        assert "gauges" in all_metrics
        assert "histograms" in all_metrics
        
        assert "timestamp" in all_metrics["metadata"]
        assert "uptime_seconds" in all_metrics["metadata"]
    
    def test_prometheus_export(self):
        """Test Prometheus format export."""
        metrics = MetricsCollector()
        
        metrics.counter("http_requests_total", labels={"method": "GET"}).inc(100)
        metrics.gauge("active_connections").set(5)
        
        output = metrics.export_prometheus()
        
        # Should contain metric definitions
        assert "# TYPE http_requests_total counter" in output
        assert 'http_requests_total{method="GET"} 100' in output
        assert "# TYPE active_connections gauge" in output
        assert "active_connections 5" in output
    
    def test_reset(self):
        """Test resetting all metrics."""
        metrics = MetricsCollector()
        
        metrics.counter("test").inc(10)
        metrics.gauge("test2").set(5)
        metrics.histogram("test3").observe(1.0)
        
        metrics.reset()
        
        assert metrics.counter("test").get() == 0
        assert metrics.gauge("test2").get() == 0
        assert metrics.histogram("test3").get_summary()["count"] == 0


class TestGetMetricsCollector:
    """Test global metrics collector singleton."""
    
    def test_singleton(self):
        """Test that get_metrics_collector returns singleton."""
        collector1 = get_metrics_collector()
        collector2 = get_metrics_collector()
        
        assert collector1 is collector2
    
    def test_state_persistence(self):
        """Test that state persists across calls."""
        collector1 = get_metrics_collector()
        collector1.counter("test").inc(5)
        
        collector2 = get_metrics_collector()
        assert collector2.counter("test").get() == 5

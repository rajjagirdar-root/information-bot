"""
Metrics Collection

Thread-safe metrics collection for monitoring collector performance and health.
Tracks counters, gauges, histograms, and provides prometheus-compatible export.
"""

import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, List, Optional


@dataclass
class Counter:
    """Thread-safe counter metric."""
    name: str
    value: int = 0
    labels: Dict[str, str] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    
    def inc(self, amount: int = 1) -> None:
        """Increment counter by amount."""
        with self._lock:
            self.value += amount
    
    def get(self) -> int:
        """Get current counter value."""
        with self._lock:
            return self.value
    
    def reset(self) -> None:
        """Reset counter to zero."""
        with self._lock:
            self.value = 0


@dataclass
class Gauge:
    """Thread-safe gauge metric (value that can go up or down)."""
    name: str
    value: float = 0.0
    labels: Dict[str, str] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    
    def set(self, value: float) -> None:
        """Set gauge to specific value."""
        with self._lock:
            self.value = value
    
    def inc(self, amount: float = 1.0) -> None:
        """Increment gauge by amount."""
        with self._lock:
            self.value += amount
    
    def dec(self, amount: float = 1.0) -> None:
        """Decrement gauge by amount."""
        with self._lock:
            self.value -= amount
    
    def get(self) -> float:
        """Get current gauge value."""
        with self._lock:
            return self.value


@dataclass
class Histogram:
    """Simple histogram for tracking distributions (e.g., request durations)."""
    name: str
    buckets: List[float] = field(default_factory=lambda: [0.1, 0.5, 1.0, 2.0, 5.0, 10.0, 30.0, 60.0])
    observations: List[float] = field(default_factory=list)
    labels: Dict[str, str] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    
    def observe(self, value: float) -> None:
        """Record an observation."""
        with self._lock:
            self.observations.append(value)
    
    def get_summary(self) -> Dict[str, float]:
        """Get histogram summary statistics."""
        with self._lock:
            if not self.observations:
                return {"count": 0, "sum": 0, "min": 0, "max": 0, "avg": 0}
            
            sorted_obs = sorted(self.observations)
            count = len(sorted_obs)
            total = sum(sorted_obs)
            
            return {
                "count": count,
                "sum": total,
                "min": sorted_obs[0],
                "max": sorted_obs[-1],
                "avg": total / count,
                "p50": sorted_obs[int(count * 0.5)],
                "p95": sorted_obs[int(count * 0.95)] if count > 1 else sorted_obs[0],
                "p99": sorted_obs[int(count * 0.99)] if count > 1 else sorted_obs[0],
            }


class MetricsCollector:
    """
    Central metrics collector for the application.
    
    Provides thread-safe metric collection with support for:
    - Counters (monotonically increasing values)
    - Gauges (values that can go up or down)
    - Histograms (distribution of values)
    
    Example:
        metrics = MetricsCollector()
        
        # Track collector runs
        metrics.counter("collector_runs_total", labels={"collector": "rss", "status": "success"}).inc()
        
        # Track active collectors
        metrics.gauge("active_collectors").set(3)
        
        # Track fetch durations
        metrics.histogram("fetch_duration_seconds", labels={"collector": "rss"}).observe(1.23)
    """
    
    def __init__(self):
        self._counters: Dict[str, Counter] = {}
        self._gauges: Dict[str, Gauge] = {}
        self._histograms: Dict[str, Histogram] = {}
        self._lock = threading.Lock()
        self.start_time = time.time()
    
    def counter(self, name: str, labels: Optional[Dict[str, str]] = None) -> Counter:
        """Get or create a counter metric."""
        labels = labels or {}
        key = self._metric_key(name, labels)
        
        with self._lock:
            if key not in self._counters:
                self._counters[key] = Counter(name=name, labels=labels)
            return self._counters[key]
    
    def gauge(self, name: str, labels: Optional[Dict[str, str]] = None) -> Gauge:
        """Get or create a gauge metric."""
        labels = labels or {}
        key = self._metric_key(name, labels)
        
        with self._lock:
            if key not in self._gauges:
                self._gauges[key] = Gauge(name=name, labels=labels)
            return self._gauges[key]
    
    def histogram(self, name: str, labels: Optional[Dict[str, str]] = None) -> Histogram:
        """Get or create a histogram metric."""
        labels = labels or {}
        key = self._metric_key(name, labels)
        
        with self._lock:
            if key not in self._histograms:
                self._histograms[key] = Histogram(name=name, labels=labels)
            return self._histograms[key]
    
    def _metric_key(self, name: str, labels: Dict[str, str]) -> str:
        """Generate unique key for metric with labels."""
        label_str = ",".join(f"{k}={v}" for k, v in sorted(labels.items()))
        return f"{name}{{{label_str}}}" if label_str else name
    
    def get_all_metrics(self) -> Dict[str, Dict]:
        """
        Get snapshot of all metrics.
        
        Returns:
            Dictionary with keys: counters, gauges, histograms, metadata
        """
        with self._lock:
            return {
                "metadata": {
                    "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f") + "Z",
                    "uptime_seconds": time.time() - self.start_time,
                },
                "counters": {
                    key: {"value": counter.get(), "labels": counter.labels}
                    for key, counter in self._counters.items()
                },
                "gauges": {
                    key: {"value": gauge.get(), "labels": gauge.labels}
                    for key, gauge in self._gauges.items()
                },
                "histograms": {
                    key: {"summary": hist.get_summary(), "labels": hist.labels}
                    for key, hist in self._histograms.items()
                },
            }
    
    def export_prometheus(self) -> str:
        """
        Export metrics in Prometheus text format.
        
        Returns:
            String in Prometheus exposition format
        """
        lines = []
        
        # Counters
        for key, counter in self._counters.items():
            label_str = self._format_labels(counter.labels)
            lines.append(f"# TYPE {counter.name} counter")
            lines.append(f"{counter.name}{label_str} {counter.get()}")
        
        # Gauges
        for key, gauge in self._gauges.items():
            label_str = self._format_labels(gauge.labels)
            lines.append(f"# TYPE {gauge.name} gauge")
            lines.append(f"{gauge.name}{label_str} {gauge.get()}")
        
        # Histograms
        for key, hist in self._histograms.items():
            summary = hist.get_summary()
            label_str = self._format_labels(hist.labels)
            lines.append(f"# TYPE {hist.name} histogram")
            lines.append(f"{hist.name}_count{label_str} {summary['count']}")
            lines.append(f"{hist.name}_sum{label_str} {summary['sum']}")
        
        return "\n".join(lines)
    
    def _format_labels(self, labels: Dict[str, str]) -> str:
        """Format labels for Prometheus format."""
        if not labels:
            return ""
        label_pairs = [f'{k}="{v}"' for k, v in sorted(labels.items())]
        return "{" + ",".join(label_pairs) + "}"
    
    def reset(self) -> None:
        """Reset all metrics (useful for testing)."""
        with self._lock:
            for counter in self._counters.values():
                counter.reset()
            for gauge in self._gauges.values():
                gauge.set(0)
            for hist in self._histograms.values():
                hist.observations.clear()


# Global metrics collector instance
_metrics_collector: Optional[MetricsCollector] = None
_metrics_lock = threading.Lock()


def get_metrics_collector() -> MetricsCollector:
    """Get the global metrics collector instance (singleton)."""
    global _metrics_collector
    if _metrics_collector is None:
        with _metrics_lock:
            if _metrics_collector is None:
                _metrics_collector = MetricsCollector()
    return _metrics_collector

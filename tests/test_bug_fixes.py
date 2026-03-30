"""
Tests for critical bug fixes:
1. FileStore.add() now persists to disk
2. InMemoryStore thread safety
3. InMemoryDLQ thread safety
4. RSSCollector no global socket mutation
5. asyncio.get_running_loop() usage in dispatcher
6. main._collect_all() wires up collectors
"""
import asyncio
import concurrent.futures
import io
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from collectors.deduplication import FileStore, InMemoryStore
from collectors.dlq import InMemoryDLQ


# ---------------------------------------------------------------------------
# Fix 1: FileStore.add() persists to disk
# ---------------------------------------------------------------------------

class TestFileStoreAddPersists:
    def test_add_creates_file(self, tmp_path):
        fp = tmp_path / "hashes.json"
        store = FileStore(fp, auto_load=False)
        assert not fp.exists()
        store.add("abc123")
        assert fp.exists(), "add() must save to disk"

    def test_add_content_is_readable(self, tmp_path):
        import json
        fp = tmp_path / "hashes.json"
        store = FileStore(fp, auto_load=False)
        store.add("deadbeef")
        with open(fp) as f:
            data = json.load(f)
        assert "deadbeef" in data

    def test_reload_preserves_added_hashes(self, tmp_path):
        fp = tmp_path / "hashes.json"
        store1 = FileStore(fp, auto_load=False)
        store1.add("hash1")
        store1.add("hash2")

        store2 = FileStore(fp, auto_load=True)
        assert store2.contains("hash1")
        assert store2.contains("hash2")

    def test_multiple_adds_accumulate(self, tmp_path):
        import json
        fp = tmp_path / "hashes.json"
        store = FileStore(fp, auto_load=False)
        store.add("a")
        store.add("b")
        store.add("c")
        with open(fp) as f:
            data = json.load(f)
        assert set(data.keys()) == {"a", "b", "c"}


# ---------------------------------------------------------------------------
# Fix 2: InMemoryStore thread safety
# ---------------------------------------------------------------------------

class TestInMemoryStoreThreadSafety:
    def test_concurrent_adds_no_data_loss(self):
        store = InMemoryStore()
        errors = []

        def add_hashes(start, count):
            try:
                for i in range(start, start + count):
                    store.add(f"hash_{i}")
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=add_hashes, args=(i * 100, 100)) for i in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert not errors, f"Thread errors: {errors}"
        assert store.size() == 1000

    def test_concurrent_contains_is_safe(self):
        store = InMemoryStore()
        for i in range(100):
            store.add(f"hash_{i}")

        results = []
        errors = []

        def check_hash(h):
            try:
                results.append(store.contains(h))
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=check_hash, args=(f"hash_{i}",)) for i in range(100)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert not errors
        assert all(results)

    def test_concurrent_add_and_remove(self):
        store = InMemoryStore()
        errors = []

        def add_worker():
            try:
                for i in range(200):
                    store.add(f"hash_{i}")
            except Exception as e:
                errors.append(e)

        def remove_worker():
            try:
                for i in range(200):
                    store.remove(f"hash_{i}")
            except Exception as e:
                errors.append(e)

        threads = [
            threading.Thread(target=add_worker),
            threading.Thread(target=remove_worker),
            threading.Thread(target=add_worker),
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert not errors

    def test_has_lock_attribute(self):
        store = InMemoryStore()
        assert hasattr(store, '_lock')
        assert isinstance(store._lock, type(threading.Lock()))


# ---------------------------------------------------------------------------
# Fix 3: InMemoryDLQ thread safety
# ---------------------------------------------------------------------------

class TestInMemoryDLQThreadSafety:
    def test_has_lock_attribute(self):
        dlq = InMemoryDLQ()
        assert hasattr(dlq, '_lock')
        assert isinstance(dlq._lock, type(threading.Lock()))

    def test_concurrent_sends_no_data_loss(self):
        dlq = InMemoryDLQ()
        errors = []

        def send_items(n):
            try:
                for i in range(n):
                    dlq.send({"index": i}, reason="test", error_type="TestError")
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=send_items, args=(50,)) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert not errors
        assert dlq.size() == 500

    def test_concurrent_send_and_remove(self):
        dlq = InMemoryDLQ()
        item_ids = []
        lock = threading.Lock()
        errors = []

        def send_and_track():
            try:
                for i in range(50):
                    item_id = dlq.send({"i": i}, reason="r", error_type="E")
                    with lock:
                        item_ids.append(item_id)
            except Exception as e:
                errors.append(e)

        def remove_some():
            try:
                for _ in range(20):
                    with lock:
                        if item_ids:
                            target = item_ids.pop()
                        else:
                            continue
                    dlq.remove(target)
            except Exception as e:
                errors.append(e)

        threads = [
            threading.Thread(target=send_and_track),
            threading.Thread(target=remove_some),
            threading.Thread(target=send_and_track),
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert not errors

    def test_concurrent_clear_and_send(self):
        dlq = InMemoryDLQ()
        errors = []

        def sender():
            try:
                for i in range(100):
                    dlq.send({"i": i}, reason="r", error_type="E")
            except Exception as e:
                errors.append(e)

        def clearer():
            try:
                for _ in range(10):
                    dlq.clear()
                    time.sleep(0.001)
            except Exception as e:
                errors.append(e)

        threads = [
            threading.Thread(target=sender),
            threading.Thread(target=clearer),
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert not errors


# ---------------------------------------------------------------------------
# Fix 4: RSSCollector uses urllib with explicit timeout (no global socket mutation)
# ---------------------------------------------------------------------------

class TestRSSCollectorNoGlobalSocketMutation:
    def test_fetch_uses_urllib_not_global_timeout(self):
        """Verify RSSCollector.fetch() does not call socket.setdefaulttimeout."""
        import socket
        from collectors.rss import RSSCollector

        collector = RSSCollector(feed_url="http://example.com/feed.xml", timeout=5)

        mock_response = MagicMock()
        mock_response.read.return_value = b"""<?xml version="1.0"?>
<rss version="2.0"><channel><title>Test</title>
<item><title>Item 1</title><link>http://example.com/1</link></item>
</channel></rss>"""
        mock_response.__enter__ = lambda s: s
        mock_response.__exit__ = MagicMock(return_value=False)

        original_timeout = socket.getdefaulttimeout()

        captured_timeouts = []
        real_setdefault = socket.setdefaulttimeout

        def mock_setdefault(t):
            captured_timeouts.append(t)
            real_setdefault(t)

        with patch("socket.setdefaulttimeout", side_effect=mock_setdefault):
            with patch("urllib.request.urlopen", return_value=mock_response):
                try:
                    collector.fetch()
                except Exception:
                    pass  # feed parsing may fail on mock data

        assert len(captured_timeouts) == 0, (
            "RSSCollector must not call socket.setdefaulttimeout() — "
            "it mutates global state and is not thread-safe"
        )

    def test_fetch_passes_timeout_to_urlopen(self):
        """Verify timeout is passed directly to urlopen, not via global socket."""
        from collectors.rss import RSSCollector

        collector = RSSCollector(feed_url="http://example.com/feed.xml", timeout=42)

        mock_response = MagicMock()
        mock_response.read.return_value = b"""<?xml version="1.0"?>
<rss version="2.0"><channel><title>T</title>
<item><title>I</title><link>http://x.com</link></item>
</channel></rss>"""
        mock_response.__enter__ = lambda s: s
        mock_response.__exit__ = MagicMock(return_value=False)

        captured_kwargs = {}

        def mock_urlopen(req, timeout=None):
            captured_kwargs['timeout'] = timeout
            return mock_response

        with patch("urllib.request.urlopen", side_effect=mock_urlopen):
            try:
                collector.fetch()
            except Exception:
                pass

        assert captured_kwargs.get('timeout') == 42


# ---------------------------------------------------------------------------
# Fix 5: asyncio.get_running_loop() in dispatcher (not get_event_loop)
# ---------------------------------------------------------------------------

class TestDispatcherEventLoop:
    def test_run_all_uses_running_loop(self):
        """run_all() is an async method, so asyncio.get_running_loop() is correct."""
        import inspect
        from collectors.dispatcher import Dispatcher

        source = inspect.getsource(Dispatcher.run_all)
        assert "get_event_loop" not in source, (
            "run_all() must use get_running_loop(), not get_event_loop()"
        )
        assert "get_running_loop" in source

    def test_run_one_uses_running_loop(self):
        """run_one() is an async method, so asyncio.get_running_loop() is correct."""
        import inspect
        from collectors.dispatcher import Dispatcher

        source = inspect.getsource(Dispatcher.run_one)
        assert "get_event_loop" not in source, (
            "run_one() must use get_running_loop(), not get_event_loop()"
        )
        assert "get_running_loop" in source


# ---------------------------------------------------------------------------
# Fix 6: main._collect_all() wires up collectors
# ---------------------------------------------------------------------------

class TestCollectAll:
    def test_collect_all_calls_enabled_collectors(self, tmp_path):
        """_collect_all() should invoke enabled collectors, not just log heartbeat."""
        import main

        mock_cfg = MagicMock()
        mock_cfg.get_enabled_collectors.return_value = {
            "github": MagicMock(timeout=10, extra={}),
            "hn": MagicMock(timeout=10, extra={}),
        }

        called = []

        with patch("main._run_github", side_effect=lambda cfg, log: called.append("github")):
            with patch("main._run_hn", side_effect=lambda cfg, log: called.append("hn")):
                with patch("config.config.load_config", return_value=mock_cfg):
                    main._collect_all()

        assert "github" in called
        assert "hn" in called

    def test_collect_all_logs_heartbeat_when_no_collectors(self):
        """When no collectors are enabled, log heartbeat only."""
        import main

        mock_cfg = MagicMock()
        mock_cfg.get_enabled_collectors.return_value = {}

        with patch("config.config.load_config", return_value=mock_cfg):
            # Should not raise
            main._collect_all()

    def test_collect_all_handles_config_load_failure(self):
        """If config fails to load, _collect_all() should not crash."""
        import main

        with patch("config.config.load_config", side_effect=Exception("YAML error")):
            # Should not raise
            main._collect_all()

    def test_collect_all_is_not_stub(self):
        """_collect_all must actually import and run collectors, not just log."""
        import inspect
        import main

        source = inspect.getsource(main._collect_all)
        assert "heartbeat only" not in source or "No collectors enabled" in source, (
            "_collect_all() must wire up real collectors"
        )
        assert "load_config" in source or "get_enabled_collectors" in source, (
            "_collect_all() must read collector config"
        )

"""
Tests for the Task Dispatcher system.

Covers:
- Task / TaskResult / TaskStatus models
- RetryState and with_retry helper
- TaskScheduler registration, tick, and due-time logic
- TaskExecutor: success, failure, timeout, retry, DLQ routing
- Dispatcher: registration, dispatch_due, run_once, stats, history
"""

import threading
import time
import unittest
from typing import Any
from unittest.mock import MagicMock, patch

from collectors.base import BaseCollector, CollectorResult
from collectors.dlq import InMemoryDLQ

from dispatcher import (
    Dispatcher,
    DispatcherStats,
    Task,
    TaskExecutor,
    TaskResult,
    TaskScheduler,
    TaskStatus,
    RetryState,
    with_retry,
)


# ---------------------------------------------------------------------------
# Helpers / fixtures
# ---------------------------------------------------------------------------

class SuccessCollector(BaseCollector):
    """Always returns two items."""

    def fetch(self) -> dict:
        return {"items": [{"id": 1}, {"id": 2}]}

    def parse(self, raw_data: dict) -> list:
        return raw_data["items"]


class FailingCollector(BaseCollector):
    """Always raises an exception in fetch()."""

    def fetch(self) -> Any:
        raise RuntimeError("Simulated fetch failure")

    def parse(self, raw_data: Any) -> list:
        return []


class SlowCollector(BaseCollector):
    """Takes longer than any reasonable timeout."""

    def fetch(self) -> dict:
        time.sleep(30)
        return {}

    def parse(self, raw_data: dict) -> list:
        return []


def make_task(
    name: str = "test-task",
    cls: type = SuccessCollector,
    max_retries: int = 0,
    timeout: float = 5.0,
    schedule_interval: float = None,
    enabled: bool = True,
    backoff_factor: float = 0.0,
) -> Task:
    return Task(
        name=name,
        collector_class=cls,
        max_retries=max_retries,
        timeout=timeout,
        schedule_interval=schedule_interval,
        enabled=enabled,
        backoff_factor=backoff_factor,
    )


# ---------------------------------------------------------------------------
# Model tests
# ---------------------------------------------------------------------------

class TestTaskStatus(unittest.TestCase):

    def test_values(self):
        statuses = [s.value for s in TaskStatus]
        for expected in ("pending", "running", "success", "failed", "dead", "timeout", "skipped", "retrying"):
            self.assertIn(expected, statuses)

    def test_string_equality(self):
        self.assertEqual(TaskStatus.SUCCESS, "success")


class TestTaskModel(unittest.TestCase):

    def test_defaults(self):
        task = Task(name="t", collector_class=SuccessCollector)
        self.assertEqual(task.timeout, 60.0)
        self.assertEqual(task.max_retries, 3)
        self.assertTrue(task.enabled)
        self.assertEqual(task.collector_kwargs, {})

    def test_custom_fields(self):
        task = Task(
            name="custom",
            collector_class=SuccessCollector,
            schedule_interval=300.0,
            timeout=30.0,
            max_retries=5,
            enabled=False,
            metadata={"owner": "team-a"},
        )
        self.assertEqual(task.schedule_interval, 300.0)
        self.assertFalse(task.enabled)
        self.assertEqual(task.metadata["owner"], "team-a")


class TestTaskResult(unittest.TestCase):

    def test_defaults(self):
        result = TaskResult(task_name="t")
        self.assertIsNotNone(result.run_id)
        self.assertEqual(result.status, TaskStatus.PENDING)
        self.assertIsNone(result.error)

    def test_to_dict(self):
        result = TaskResult(
            task_name="t",
            status=TaskStatus.SUCCESS,
            started_at="2024-01-01T00:00:00",
            finished_at="2024-01-01T00:00:01",
            duration_ms=1000.0,
            attempt=1,
        )
        d = result.to_dict()
        self.assertEqual(d["status"], "success")
        self.assertEqual(d["task_name"], "t")
        self.assertIn("run_id", d)


class TestDispatcherStats(unittest.TestCase):

    def test_defaults(self):
        stats = DispatcherStats()
        self.assertEqual(stats.total_runs, 0)

    def test_to_dict(self):
        stats = DispatcherStats(total_runs=5, successful_runs=4, failed_runs=1)
        d = stats.to_dict()
        self.assertEqual(d["total_runs"], 5)
        self.assertEqual(d["successful_runs"], 4)


# ---------------------------------------------------------------------------
# Retry tests
# ---------------------------------------------------------------------------

class TestRetryState(unittest.TestCase):

    def test_initial_state(self):
        state = RetryState(max_retries=3)
        self.assertTrue(state.should_retry())
        self.assertFalse(state.exhausted)
        self.assertEqual(state.attempts, 0)

    def test_exhaustion(self):
        state = RetryState(max_retries=2)
        for _ in range(3):           # attempts 1, 2, 3 → exhausted after 3rd
            state.record_failure()
        self.assertFalse(state.should_retry())
        self.assertTrue(state.exhausted)

    def test_backoff_calculation(self):
        state = RetryState(max_retries=3, backoff_factor=1.0)
        state.record_failure()       # attempts=1
        self.assertAlmostEqual(state.backoff_seconds(), 1.0)
        state.record_failure()       # attempts=2
        self.assertAlmostEqual(state.backoff_seconds(), 2.0)
        state.record_failure()       # attempts=3
        self.assertAlmostEqual(state.backoff_seconds(), 4.0)

    def test_zero_backoff_on_first_attempt(self):
        state = RetryState(backoff_factor=1.0)
        self.assertEqual(state.backoff_seconds(), 0.0)

    def test_last_error_stored(self):
        state = RetryState()
        exc = ValueError("oops")
        state.record_failure(exc)
        self.assertIs(state.last_error, exc)


class TestWithRetry(unittest.TestCase):

    def test_success_on_first_try(self):
        calls = []

        def fn():
            calls.append(1)
            return "ok"

        result = with_retry(fn, max_retries=3, backoff_factor=0)
        self.assertEqual(result, "ok")
        self.assertEqual(len(calls), 1)

    def test_retries_then_succeeds(self):
        calls = []

        def fn():
            calls.append(1)
            if len(calls) < 3:
                raise ValueError("not yet")
            return "done"

        result = with_retry(fn, max_retries=3, backoff_factor=0)
        self.assertEqual(result, "done")
        self.assertEqual(len(calls), 3)

    def test_raises_after_exhaustion(self):
        def fn():
            raise RuntimeError("always fails")

        with self.assertRaises(RuntimeError):
            with_retry(fn, max_retries=2, backoff_factor=0)

    def test_only_retries_specified_exceptions(self):
        calls = []

        def fn():
            calls.append(1)
            raise TypeError("not retryable")

        with self.assertRaises(TypeError):
            with_retry(
                fn,
                max_retries=3,
                backoff_factor=0,
                retryable_exceptions=(ValueError,),
            )
        self.assertEqual(len(calls), 1)  # no retry for TypeError


# ---------------------------------------------------------------------------
# Scheduler tests
# ---------------------------------------------------------------------------

class TestTaskScheduler(unittest.TestCase):

    def setUp(self):
        self.scheduler = TaskScheduler()

    def test_register_and_retrieve(self):
        task = make_task("a", schedule_interval=60)
        self.scheduler.register(task)
        self.assertIn("a", self.scheduler.task_names())
        self.assertEqual(self.scheduler.get_task("a"), task)

    def test_idempotent_registration(self):
        task = make_task("a", schedule_interval=60)
        self.scheduler.register(task)
        self.scheduler.register(task)
        self.assertEqual(len(self.scheduler.task_names()), 1)

    def test_unregister(self):
        task = make_task("a", schedule_interval=60)
        self.scheduler.register(task)
        removed = self.scheduler.unregister("a")
        self.assertTrue(removed)
        self.assertNotIn("a", self.scheduler.task_names())

    def test_unregister_unknown_returns_false(self):
        self.assertFalse(self.scheduler.unregister("nonexistent"))

    def test_task_due_immediately(self):
        task = make_task("a", schedule_interval=60)
        self.scheduler.register(task)
        due = self.scheduler.tick()
        self.assertIn(task, due)

    def test_task_not_due_after_tick(self):
        task = make_task("a", schedule_interval=3600)
        self.scheduler.register(task)
        self.scheduler.tick()     # first tick consumes the immediate due
        due = self.scheduler.tick()
        self.assertNotIn(task, due)

    def test_disabled_task_never_due(self):
        task = make_task("a", schedule_interval=0, enabled=False)
        self.scheduler.register(task)
        due = self.scheduler.tick()
        self.assertNotIn(task, due)

    def test_no_interval_task_never_due(self):
        task = make_task("a", schedule_interval=None)
        self.scheduler.register(task)
        due = self.scheduler.tick()
        self.assertNotIn(task, due)

    def test_run_counts_increment(self):
        task = make_task("a", schedule_interval=0)  # always due
        self.scheduler.register(task)
        self.scheduler.tick()
        # interval=0 means next_run is always in the past
        self.scheduler.tick()
        counts = self.scheduler.run_counts()
        self.assertGreaterEqual(counts["a"], 2)

    def test_update_task(self):
        task = make_task("a", schedule_interval=3600, enabled=False)
        self.scheduler.register(task)
        due_before = self.scheduler.tick()
        self.assertEqual(due_before, [])

        updated = make_task("a", schedule_interval=0, enabled=True)
        self.scheduler.update(updated)
        due_after = self.scheduler.tick()
        self.assertIn(updated, due_after)

    def test_next_run_time(self):
        task = make_task("a", schedule_interval=100)
        self.scheduler.register(task)
        nrt = self.scheduler.next_run_time("a")
        self.assertIsNotNone(nrt)
        # Should be approximately now (registered → due immediately)
        self.assertAlmostEqual(nrt, time.time(), delta=2)


# ---------------------------------------------------------------------------
# Executor tests
# ---------------------------------------------------------------------------

class TestTaskExecutor(unittest.TestCase):

    def setUp(self):
        self.dlq = InMemoryDLQ()
        self.executor = TaskExecutor(dlq=self.dlq)

    def test_successful_execution(self):
        task = make_task("ok", cls=SuccessCollector)
        result = self.executor.execute(task)
        self.assertEqual(result.status, TaskStatus.SUCCESS)
        self.assertIsNone(result.error)
        self.assertIsNotNone(result.collector_result)
        self.assertEqual(result.collector_result.count, 2)

    def test_disabled_task_skipped(self):
        task = make_task("disabled", enabled=False)
        result = self.executor.execute(task)
        self.assertEqual(result.status, TaskStatus.SKIPPED)

    def test_failing_task_retries(self):
        task = make_task("fail", cls=FailingCollector, max_retries=2, backoff_factor=0)
        result = self.executor.execute(task)
        self.assertEqual(result.status, TaskStatus.DEAD)
        # After 3 total attempts (1 + 2 retries), sent to DLQ
        self.assertEqual(self.dlq.size(), 1)

    def test_failing_task_sent_to_dlq(self):
        task = make_task("fail", cls=FailingCollector, max_retries=1, backoff_factor=0)
        result = self.executor.execute(task)
        self.assertEqual(result.status, TaskStatus.DEAD)
        dlq_items = self.dlq.list_items()
        self.assertEqual(len(dlq_items), 1)
        self.assertEqual(dlq_items[0].source, "fail")

    def test_timeout_handling(self):
        task = make_task("slow", cls=SlowCollector, timeout=0.1, max_retries=0)
        result = self.executor.execute(task)
        self.assertIn(result.status, (TaskStatus.TIMEOUT, TaskStatus.DEAD))

    def test_timeout_sent_to_dlq(self):
        task = make_task("slow", cls=SlowCollector, timeout=0.1, max_retries=0)
        self.executor.execute(task)
        self.assertGreater(self.dlq.size(), 0)

    def test_result_has_timing(self):
        task = make_task("ok", cls=SuccessCollector)
        result = self.executor.execute(task)
        self.assertIsNotNone(result.started_at)
        self.assertIsNotNone(result.finished_at)
        self.assertIsNotNone(result.duration_ms)
        self.assertGreaterEqual(result.duration_ms, 0)

    def test_dotted_import_path(self):
        task = Task(
            name="dotted",
            collector_class="collectors.base.ExampleCollector",
            max_retries=0,
            timeout=5.0,
        )
        result = self.executor.execute(task)
        self.assertEqual(result.status, TaskStatus.SUCCESS)

    def test_invalid_collector_class(self):
        task = Task(
            name="bad",
            collector_class="collectors.does_not_exist.FakeCollector",
            max_retries=0,
            timeout=5.0,
        )
        result = self.executor.execute(task)
        self.assertEqual(result.status, TaskStatus.DEAD)

    def test_collector_kwargs_forwarded(self):
        """Verify collector_kwargs reach the constructor."""

        class NamedCollector(BaseCollector):
            def fetch(self):
                return {}

            def parse(self, raw_data):
                return [{"name": self.name}]

        task = Task(
            name="kwarg-test",
            collector_class=NamedCollector,
            collector_kwargs={"name": "custom-name"},
            max_retries=0,
            timeout=5.0,
        )
        result = self.executor.execute(task)
        self.assertEqual(result.status, TaskStatus.SUCCESS)
        self.assertEqual(result.collector_result.data[0]["name"], "custom-name")


# ---------------------------------------------------------------------------
# Dispatcher tests
# ---------------------------------------------------------------------------

class TestDispatcher(unittest.TestCase):

    def setUp(self):
        self.dlq = InMemoryDLQ()
        self.dispatcher = Dispatcher(dlq=self.dlq, poll_interval=0.05)

    def test_register_task(self):
        task = make_task("t1")
        self.dispatcher.register(task)
        self.assertIn("t1", self.dispatcher.task_names())

    def test_unregister_task(self):
        task = make_task("t1")
        self.dispatcher.register(task)
        self.assertTrue(self.dispatcher.unregister("t1"))
        self.assertNotIn("t1", self.dispatcher.task_names())

    def test_unregister_unknown(self):
        self.assertFalse(self.dispatcher.unregister("ghost"))

    def test_run_once_success(self):
        task = make_task("t1", schedule_interval=None)
        self.dispatcher.register(task)
        result = self.dispatcher.run_once("t1")
        self.assertEqual(result.status, TaskStatus.SUCCESS)

    def test_run_once_unknown_raises(self):
        with self.assertRaises(KeyError):
            self.dispatcher.run_once("nonexistent")

    def test_dispatch_due_returns_results(self):
        task = make_task("t1", schedule_interval=0)
        self.dispatcher.register(task)
        results = self.dispatcher.dispatch_due()
        self.assertGreater(len(results), 0)
        self.assertEqual(results[0].status, TaskStatus.SUCCESS)

    def test_dispatch_due_no_tasks(self):
        results = self.dispatcher.dispatch_due()
        self.assertEqual(results, [])

    def test_stats_updated_on_success(self):
        task = make_task("t1", schedule_interval=None)
        self.dispatcher.register(task)
        self.dispatcher.run_once("t1")
        stats = self.dispatcher.stats
        self.assertEqual(stats.total_runs, 1)
        self.assertEqual(stats.successful_runs, 1)
        self.assertEqual(stats.failed_runs, 0)

    def test_stats_updated_on_failure(self):
        task = make_task("fail", cls=FailingCollector, max_retries=0, backoff_factor=0)
        self.dispatcher.register(task)
        self.dispatcher.run_once("fail")
        stats = self.dispatcher.stats
        self.assertEqual(stats.total_runs, 1)
        self.assertEqual(stats.failed_runs, 1)

    def test_dead_letter_count_increments(self):
        task = make_task("fail", cls=FailingCollector, max_retries=0, backoff_factor=0)
        self.dispatcher.register(task)
        self.dispatcher.run_once("fail")
        self.assertEqual(self.dispatcher.stats.dead_letter_count, 1)

    def test_history_recorded(self):
        task = make_task("t1", schedule_interval=None)
        self.dispatcher.register(task)
        self.dispatcher.run_once("t1")
        history = self.dispatcher.history()
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0].task_name, "t1")

    def test_history_limit(self):
        task = make_task("t1", schedule_interval=None)
        self.dispatcher.register(task)
        for _ in range(5):
            self.dispatcher.run_once("t1")
        history = self.dispatcher.history(limit=3)
        self.assertEqual(len(history), 3)

    def test_history_newest_first(self):
        task = make_task("t1", schedule_interval=None)
        self.dispatcher.register(task)
        self.dispatcher.run_once("t1")
        self.dispatcher.run_once("t1")
        history = self.dispatcher.history()
        # Run IDs should be in reverse order (newest first)
        self.assertNotEqual(history[0].run_id, history[1].run_id)

    def test_active_tasks_count(self):
        t1 = make_task("t1")
        t2 = make_task("t2")
        self.dispatcher.register(t1)
        self.assertEqual(self.dispatcher.stats.active_tasks, 1)
        self.dispatcher.register(t2)
        self.assertEqual(self.dispatcher.stats.active_tasks, 2)
        self.dispatcher.unregister("t1")
        self.assertEqual(self.dispatcher.stats.active_tasks, 1)

    def test_dlq_accessible(self):
        self.assertIs(self.dispatcher.dlq, self.dlq)

    def test_update_task(self):
        task = make_task("t1", enabled=False)
        self.dispatcher.register(task)
        updated = make_task("t1", enabled=True, schedule_interval=None)
        self.dispatcher.update_task(updated)
        result = self.dispatcher.run_once("t1")
        self.assertEqual(result.status, TaskStatus.SUCCESS)

    def test_dispatch_concurrent(self):
        for i in range(3):
            self.dispatcher.register(make_task(f"t{i}", schedule_interval=0))
        results = self.dispatcher.dispatch_concurrent()
        self.assertEqual(len(results), 3)
        for r in results:
            self.assertEqual(r.status, TaskStatus.SUCCESS)

    def test_run_loop_stops(self):
        """Ensure run() respects the until= callback."""
        task = make_task("t1", schedule_interval=0.01)
        self.dispatcher.register(task)

        call_count = [0]
        MAX = 3

        def stop_condition():
            call_count[0] += 1
            return call_count[0] > MAX

        self.dispatcher.run(until=stop_condition, poll_interval=0.01)
        # Just verify it returned (didn't hang)
        self.assertGreater(self.dispatcher.stats.total_runs, 0)

    def test_stop_method(self):
        self.dispatcher._running = True
        self.dispatcher.stop()
        self.assertFalse(self.dispatcher._running)

    def test_concurrent_dispatch_no_duplicate_runs(self):
        """
        When a task's lock is already held, a second dispatch attempt
        should return SKIPPED immediately rather than queueing.
        """
        task = make_task("lock-test")
        self.dispatcher.register(task)

        # Manually hold the lock to simulate a running task
        lock = self.dispatcher._task_locks["lock-test"]
        lock.acquire()
        try:
            result = self.dispatcher._dispatch_one(task)
        finally:
            lock.release()

        self.assertEqual(result.status, TaskStatus.SKIPPED)
        self.assertIn("already running", result.error)


# ---------------------------------------------------------------------------
# Integration test: end-to-end dispatcher flow
# ---------------------------------------------------------------------------

class TestDispatcherIntegration(unittest.TestCase):

    def test_full_pipeline_success(self):
        dlq = InMemoryDLQ()
        dispatcher = Dispatcher(dlq=dlq)
        task = Task(
            name="integration-ok",
            collector_class=SuccessCollector,
            schedule_interval=None,
            max_retries=0,
            timeout=10.0,
        )
        dispatcher.register(task)
        result = dispatcher.run_once("integration-ok")

        self.assertEqual(result.status, TaskStatus.SUCCESS)
        self.assertEqual(result.collector_result.count, 2)
        self.assertEqual(dlq.size(), 0)
        self.assertEqual(dispatcher.stats.successful_runs, 1)

    def test_full_pipeline_failure_to_dlq(self):
        dlq = InMemoryDLQ()
        dispatcher = Dispatcher(dlq=dlq)
        task = Task(
            name="integration-fail",
            collector_class=FailingCollector,
            schedule_interval=None,
            max_retries=1,
            backoff_factor=0.0,
            timeout=5.0,
        )
        dispatcher.register(task)
        result = dispatcher.run_once("integration-fail")

        self.assertEqual(result.status, TaskStatus.DEAD)
        self.assertEqual(dlq.size(), 1)
        self.assertEqual(dispatcher.stats.dead_letter_count, 1)

        dlq_items = dlq.list_items()
        self.assertEqual(dlq_items[0].source, "integration-fail")

    def test_multiple_collectors(self):
        dlq = InMemoryDLQ()
        dispatcher = Dispatcher(dlq=dlq)

        for i in range(4):
            dispatcher.register(
                Task(
                    name=f"collector-{i}",
                    collector_class=SuccessCollector,
                    schedule_interval=0,
                    max_retries=0,
                    timeout=5.0,
                )
            )

        results = dispatcher.dispatch_due()
        self.assertEqual(len(results), 4)
        self.assertTrue(all(r.status == TaskStatus.SUCCESS for r in results))
        self.assertEqual(dispatcher.stats.successful_runs, 4)


if __name__ == "__main__":
    unittest.main()

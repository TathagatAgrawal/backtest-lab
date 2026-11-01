"""Job manager tests with real spawned worker processes and stub job functions."""

import time

import pytest

from backtest_lab.jobs import JobManager
from backtest_lab.store.db import Store


def _queue_run(store: Store, run_id: str) -> None:
    """Insert a queued run record."""
    store.save_run({"id": run_id, "strategy_name": "t", "symbol": "SPY", "start": "2020-01-01", "end": None,
                    "params": {}, "run_config": {}, "status": "queued"})


@pytest.fixture
def store(tmp_path):
    """Fresh store."""
    return Store(tmp_path)


def test_job_runs_in_worker_and_records_progress(store, tmp_path):
    """A job runs in a worker process; its result and final progress are stored."""
    jm = JobManager(store, str(tmp_path), workers=1, runner="tests.job_stubs:quick_job")
    _queue_run(store, "r1")
    jm.submit("r1", ({}, None, {}, str(tmp_path)))
    assert jm.wait("r1", 120)
    run = store.get_run("r1")
    assert run["status"] == "succeeded" and run["progress"] == 1.0 and run["symbol_name"] == "Stub"
    assert run["total_return"] == 0.1
    jm.shutdown()


def test_cancel_running_job_terminates_worker(store, tmp_path):
    """Cancelling a running job stops it promptly, and the next job still runs on a fresh worker."""
    jm = JobManager(store, str(tmp_path), workers=1, runner="tests.job_stubs:slow_job")
    _queue_run(store, "slow")
    jm.submit("slow", ({}, None, {}, str(tmp_path)))
    deadline = time.time() + 120
    while store.get_run("slow")["progress_msg"] != "Sleeping" and time.time() < deadline:
        time.sleep(0.1)
    assert store.get_run("slow")["status"] == "running"
    t0 = time.time()
    assert jm.cancel("slow")
    assert jm.wait("slow", 15) and time.time() - t0 < 15
    assert store.get_run("slow")["status"] == "cancelled"
    jm.runner = "tests.job_stubs:quick_job"  # the replacement worker picks up the new runner
    _queue_run(store, "after")
    jm.submit("after", ({}, None, {}, str(tmp_path)))
    assert jm.wait("after", 120) and store.get_run("after")["status"] == "succeeded"
    jm.shutdown()


def test_cancel_queued_job(store, tmp_path):
    """A job waiting behind another can be cancelled before it starts."""
    jm = JobManager(store, str(tmp_path), workers=1, runner="tests.job_stubs:slow_job")
    _queue_run(store, "first")
    _queue_run(store, "second")
    jm.submit("first", ({}, None, {}, str(tmp_path)))
    jm.submit("second", ({}, None, {}, str(tmp_path)))
    assert jm.cancel("second")
    assert store.get_run("second")["status"] == "cancelled"
    jm.cancel("first")
    jm.wait("first", 15)
    jm.shutdown()


def test_failure_is_recorded_with_code(store, tmp_path):
    """Errors keep their machine-readable code and hint."""
    jm = JobManager(store, str(tmp_path), workers=1, runner="tests.job_stubs:failing_job")
    _queue_run(store, "bad")
    jm.submit("bad", ({}, None, {}, str(tmp_path)))
    assert jm.wait("bad", 120)
    run = store.get_run("bad")
    assert run["status"] == "failed" and run["error"]["code"] == "unknown_symbol" and run["error"]["hint"]
    jm.shutdown()


def test_unfinished_runs_marked_interrupted(store):
    """Runs left queued or running by a previous process are marked interrupted on startup."""
    _queue_run(store, "orphan")
    assert store.mark_interrupted() == 1
    assert store.get_run("orphan")["status"] == "interrupted"

"""Background execution of backtests and optimizations: queue, progress, cancellation (local, single machine).

Each worker is a long-lived *spawned* process (NautilusTrader and pandas are
imported once, so jobs start instantly) connected by a pipe. A dispatcher thread
per worker takes queued runs, forwards progress messages to the store, and on
cancellation terminates the worker process and starts a fresh one, so even a
long-running simulation stops immediately. Results are written by the worker
(CSV files) and recorded by the dispatcher.

``inline=True`` runs jobs synchronously in the calling thread (used by tests).
"""

from __future__ import annotations

import logging
import multiprocessing as mp
import os
import queue
import threading
import time
import traceback
from dataclasses import dataclass, field
from typing import Any

from backtest_lab.store.db import Store

log = logging.getLogger(__name__)
JOB_TIMEOUT_S = 30 * 60


def _error_payload(exc: BaseException) -> dict:
    """Serialise an exception for the run record and API (keeps codes/hints of known errors)."""
    from backtest_lab.data.bars import DataError
    from backtest_lab.spec.validate import SpecValidationError

    if isinstance(exc, DataError):
        return {"type": "DataError", "code": exc.code, "message": exc.message, "hint": exc.hint}
    if isinstance(exc, SpecValidationError):
        return {"type": "SpecValidationError", "code": "validation_error", "message": str(exc),
                "errors": [e.as_dict() for e in exc.errors]}
    return {"type": type(exc).__name__, "code": "run_failed", "message": str(exc)}


DEFAULT_RUNNER = "backtest_lab.runner:run_and_store"
OPTIMIZATION_RUNNER = "backtest_lab.optimize.engine:run_optimization"


def _import(path: str):
    """Import ``module:function``."""
    import importlib

    module, func = path.split(":")
    return getattr(importlib.import_module(module), func)


def _worker_main(conn, data_dir: str, runner: str) -> None:
    """Worker process loop: receive (job_id, runner path, args), run, send progress and the result."""
    os.environ["BACKTEST_LAB_DATA_DIR"] = data_dir
    funcs = {runner: _import(runner)}  # heavy imports happen once per worker

    conn.send(("ready", None, None))
    while True:
        try:
            msg = conn.recv()
        except EOFError:
            return
        if msg is None:
            return
        run_id, path, args = msg
        if path not in funcs:
            funcs[path] = _import(path)
        run_and_store = funcs[path]

        def progress(frac: float, text: str, _rid: str = run_id) -> None:
            """Forward stage progress to the dispatcher."""
            conn.send(("progress", _rid, (frac, text)))

        try:
            result = run_and_store(*args, progress=progress)
            conn.send(("done", run_id, result))
        except BaseException as exc:  # report every failure, keep the worker alive
            log.debug("run %s failed: %s", run_id, traceback.format_exc())
            conn.send(("error", run_id, _error_payload(exc)))


class _Worker:
    """A spawned worker process and its pipe."""

    def __init__(self, data_dir: str, runner: str):
        """Start the process and wait until it has finished importing."""
        ctx = mp.get_context("spawn")
        self.conn, child = ctx.Pipe()
        self.proc = ctx.Process(target=_worker_main, args=(child, data_dir, runner), daemon=True)
        self.proc.start()
        child.close()
        if not self.conn.poll(120) or self.conn.recv()[0] != "ready":
            raise RuntimeError("Backtest worker failed to start.")

    def stop(self, hard: bool = False) -> None:
        """Stop the process (terminate immediately when ``hard``)."""
        try:
            if hard:
                self.proc.terminate()
            else:
                self.conn.send(None)
            self.proc.join(5)
            if self.proc.is_alive():
                self.proc.kill()
        except Exception:
            pass


@dataclass
class _Job:
    """A queued or running backtest or optimization."""

    run_id: str
    args: tuple
    kind: str = "backtest"
    done: threading.Event = field(default_factory=threading.Event)
    cancel: threading.Event = field(default_factory=threading.Event)


class JobManager:
    """Queue and run backtests in worker processes, recording state in the store."""

    def __init__(self, store: Store, data_dir: str, workers: int = 2, inline: bool = False,
                 runner: str = DEFAULT_RUNNER):
        """Create the manager; workers start lazily on the first submitted job.

        ``runner`` is the ``module:function`` executed for each job (tests substitute a stub).
        """
        self.store = store
        self.runner = runner
        self.runners = {"optimization": OPTIMIZATION_RUNNER}
        self.updaters = {"backtest": store.update_run, "optimization": store.update_optimization}
        self.data_dir = data_dir
        self.n_workers = max(1, workers)
        self.inline = inline
        self.jobs: dict[str, _Job] = {}
        self.queue: queue.Queue[_Job | None] = queue.Queue()
        self.threads: list[threading.Thread] = []
        self._started = False
        self._lock = threading.Lock()

    # Public API -------------------------------------------------------------------------------
    def _path(self, job: _Job) -> str:
        """Runner function for a job kind."""
        return self.runner if job.kind == "backtest" else self.runners[job.kind]

    def _update(self, job: _Job, **fields: Any) -> None:
        """Write fields to the job's record (runs or optimizations)."""
        self.updaters[job.kind](job.run_id, **fields)

    def submit(self, run_id: str, args: tuple, kind: str = "backtest") -> None:
        """Queue a job (or execute it now in inline mode)."""
        job = _Job(run_id, args, kind)
        self.jobs[run_id] = job
        if self.inline:
            self._run_inline(job)
            return
        self._ensure_started()
        self.queue.put(job)

    def wait(self, run_id: str, timeout: float) -> bool:
        """Block until a run finishes or ``timeout`` seconds pass; True when finished."""
        job = self.jobs.get(run_id)
        return True if job is None else job.done.wait(timeout)

    def cancel(self, run_id: str) -> bool:
        """Request cancellation; False when the run is unknown or already finished."""
        job = self.jobs.get(run_id)
        if job is None or job.done.is_set():
            return False
        job.cancel.set()
        get = self.store.get_run if job.kind == "backtest" else self.store.get_optimization
        run = get(run_id)
        if run and run["status"] == "queued":
            self._finish(job, status="cancelled", progress_msg="Cancelled before it started.")
        return True

    def shutdown(self) -> None:
        """Stop all workers."""
        for _ in self.threads:
            self.queue.put(None)

    # Internals ----------------------------------------------------------------------------------
    def _ensure_started(self) -> None:
        """Start dispatcher threads (each owns one worker process)."""
        with self._lock:
            if self._started:
                return
            for i in range(self.n_workers):
                t = threading.Thread(target=self._dispatch_loop, name=f"backtest-dispatch-{i}", daemon=True)
                t.start()
                self.threads.append(t)
            self._started = True

    def _finish(self, job: _Job, **fields: Any) -> None:
        """Record the final state and release waiters."""
        if not job.done.is_set():
            self._update(job, **fields)
            job.done.set()

    def _run_inline(self, job: _Job) -> None:
        """Synchronous execution path (tests)."""
        run_and_store = _import(self._path(job))

        t0 = time.time()
        self._update(job, status="running", progress=0.0, progress_msg="Starting")
        try:
            result = run_and_store(*job.args, progress=lambda f, m: self._update(job, progress=f, progress_msg=m))
            self._finish(job, status="succeeded", progress=1.0, progress_msg="Done",
                         **{"duration_ms": int((time.time() - t0) * 1000), **result})
        except BaseException as exc:
            self._finish(job, status="failed", error=_error_payload(exc), duration_ms=int((time.time() - t0) * 1000))

    def _dispatch_loop(self) -> None:
        """Take jobs from the queue and run them on this thread's worker process."""
        worker: _Worker | None = None
        while True:
            job = self.queue.get()
            if job is None:
                if worker:
                    worker.stop()
                return
            if job.cancel.is_set() or job.done.is_set():
                continue
            try:
                worker = worker or _Worker(self.data_dir, self.runner)
            except Exception as exc:
                self._finish(job, status="failed", error={"type": "WorkerError", "code": "worker_unavailable",
                                                          "message": str(exc)})
                continue
            worker = self._run_on(worker, job)

    def _run_on(self, worker: _Worker, job: _Job) -> _Worker | None:
        """Run one job on a worker; returns the worker to reuse (None if it had to be killed)."""
        t0 = time.time()
        self._update(job, status="running", progress=0.0, progress_msg="Starting")
        worker.conn.send((job.run_id, self._path(job), job.args))
        while True:
            if job.cancel.is_set():
                worker.stop(hard=True)
                self._finish(job, status="cancelled", progress_msg="Cancelled while running.",
                             duration_ms=int((time.time() - t0) * 1000))
                return None
            if time.time() - t0 > JOB_TIMEOUT_S:
                worker.stop(hard=True)
                self._finish(job, status="failed", error={"type": "Timeout", "code": "timeout",
                                                          "message": f"Run exceeded {JOB_TIMEOUT_S // 60} minutes."})
                return None
            if not worker.proc.is_alive():
                self._finish(job, status="failed", error={"type": "WorkerCrash", "code": "worker_crashed",
                                                          "message": "The backtest worker process exited unexpectedly."})
                return None
            if not worker.conn.poll(0.1):
                continue
            kind, run_id, payload = worker.conn.recv()
            if kind == "progress":
                frac, text = payload
                self._update(job, progress=frac, progress_msg=text)
            elif kind == "done":
                self._finish(job, status="succeeded", progress=1.0, progress_msg="Done",
                             **{"duration_ms": int((time.time() - t0) * 1000), **payload})
                return worker
            elif kind == "error":
                self._finish(job, status="failed", error=payload, duration_ms=int((time.time() - t0) * 1000))
                return worker

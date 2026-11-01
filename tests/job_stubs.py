"""Stub job functions for job-manager tests (imported inside spawned worker processes)."""

import time


def quick_job(spec, params, run, folder, progress=None):
    """Report progress twice and return a minimal result."""
    progress(0.5, "Halfway")
    return {"metrics": {"total_return": 0.1, "trades": 1}, "files": {}, "currency": "USD", "symbol_name": "Stub"}


def slow_job(spec, params, run, folder, progress=None):
    """Run for a long time so the test can cancel it mid-flight."""
    progress(0.1, "Sleeping")
    time.sleep(60)
    return {"metrics": {}, "files": {}}


def failing_job(spec, params, run, folder, progress=None):
    """Raise a data error like an unknown symbol would."""
    from backtest_lab.data.bars import DataError

    raise DataError("unknown_symbol", "No data found for symbol 'NOPE'.", "Search for the symbol.")

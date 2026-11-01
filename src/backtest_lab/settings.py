"""Runtime settings read from environment variables."""

from __future__ import annotations

import os
from pathlib import Path


def data_dir() -> Path:
    """Root directory for the bar cache, results CSVs and the SQLite database.

    Defaults to ``./.data`` (git-ignored); override with ``BACKTEST_LAB_DATA_DIR``.
    """
    path = Path(os.environ.get("BACKTEST_LAB_DATA_DIR", ".data")).resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path

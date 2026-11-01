"""Shared fixtures: synthetic bars and a network-free data layer."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from backtest_lab.data import bars as bars_mod


def make_bars(closes: list[float] | np.ndarray, start: str = "2020-01-02", opens=None, highs=None, lows=None) -> pd.DataFrame:
    """Build close-timestamped daily bars from explicit prices (defaults: open = previous close)."""
    closes = np.asarray(closes, dtype=float)
    dates = pd.bdate_range(start, periods=len(closes))
    idx = (dates.tz_localize("America/New_York") + pd.Timedelta(hours=16)).tz_convert("UTC").as_unit("ns")
    opens = np.asarray(opens if opens is not None else np.r_[closes[0], closes[:-1]], dtype=float)
    highs = np.asarray(highs if highs is not None else np.maximum(opens, closes), dtype=float)
    lows = np.asarray(lows if lows is not None else np.minimum(opens, closes), dtype=float)
    return pd.DataFrame({"open": opens, "high": highs, "low": lows, "close": closes,
                         "volume": np.full(len(closes), 1e6)}, index=pd.DatetimeIndex(idx, name="ts"))


def random_walk(n: int = 1500, seed: int = 0, start: str = "2015-01-02", drift: float = 0.0003) -> pd.DataFrame:
    """Geometric random-walk OHLCV bars (``drift`` is the mean daily log return)."""
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(drift, 0.012, n)))
    opens = close * np.exp(rng.normal(0, 0.004, n))
    highs = np.maximum(opens, close) * (1 + np.abs(rng.normal(0, 0.006, n)))
    lows = np.minimum(opens, close) * (1 - np.abs(rng.normal(0, 0.006, n)))
    df = make_bars(close, start, opens, highs, lows)
    df["volume"] = rng.integers(5e5, 5e6, n).astype(float)
    return df


def pytest_addoption(parser):
    """Register ``--update-goldens`` for regenerating golden regression results."""
    parser.addoption("--update-goldens", action="store_true", default=False,
                     help="Rewrite tests/golden/data from the current engine output.")


@pytest.fixture
def update_goldens(request) -> bool:
    """Whether golden files should be rewritten instead of compared."""
    return bool(request.config.getoption("--update-goldens"))


@pytest.fixture
def fake_data(monkeypatch, tmp_path):
    """Route all bar loading to an in-memory dict of symbol -> bars."""
    monkeypatch.setenv("BACKTEST_LAB_DATA_DIR", str(tmp_path))
    datasets: dict[str, pd.DataFrame] = {"SPY": random_walk(1500, 1), "QQQ": random_walk(1500, 2)}

    def fetch(symbol: str, refresh=None) -> pd.DataFrame:
        """Return synthetic bars or raise like the real provider."""
        if symbol.upper() not in datasets:
            raise bars_mod.DataError("unknown_symbol", f"No data found for symbol '{symbol}'.")
        return datasets[symbol.upper()]

    monkeypatch.setattr(bars_mod, "fetch_cached", fetch)
    return datasets

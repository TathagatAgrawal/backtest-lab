"""Daily bar loading with a local Parquet cache (yfinance provider).

Bars are normalised so the index is the **UTC timestamp of the session close**
(16:00 America/New_York for US listings), which is when a daily bar becomes known. This is the
convention NautilusTrader requires for ``ts_init`` (docs/DESIGN.md pitfall P4).

Yahoo data is for personal use only; this provider is for internal testing.
Prices are Yahoo's split- and dividend-adjusted series (``total_return`` mode).
Early-close sessions are still stamped 16:00; this is conservative (the bar is
treated as known slightly later than it really was). Symbols outside US
exchanges (crypto ``BTC-USD``, FX ``EURUSD=X``, foreign listings ``VOD.L``) are
stamped at 00:00 UTC of the *next* day, which is never earlier than their real
close, so the rule can delay a bar but never leak it early.
"""

from __future__ import annotations

import datetime as dt
import re
import time
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

from backtest_lab.settings import data_dir

SYMBOL_RE = re.compile(r"^[A-Za-z0-9.\-^=]{1,20}$")
REFRESH_AFTER_S = 12 * 3600


class DataError(Exception):
    """Raised when bars cannot be obtained; ``code`` is a stable machine-readable reason."""

    def __init__(self, code: str, message: str, hint: str | None = None):
        """Store the error code, message and optional hint."""
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint


def _cache_path(symbol: str) -> Path:
    """Return the Parquet cache file for a symbol's daily bars."""
    safe = symbol.upper().replace("^", "_IDX_").replace("=", "_EQ_")
    path = data_dir() / "bars" / "yfinance" / "1d" / f"{safe}.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def is_us_listing(symbol: str) -> bool:
    """True for plain US tickers and ^indices, which use the 16:00 New York close."""
    return re.fullmatch(r"\^?[A-Za-z]{1,6}", symbol) is not None


def normalize(df: pd.DataFrame, symbol: str = "SPY") -> pd.DataFrame:
    """Convert a date-indexed OHLCV frame to close-timestamped, validated bars."""
    df = df.rename(columns=str.lower)[["open", "high", "low", "close", "volume"]].astype("float64")
    df = df.dropna(subset=["open", "high", "low", "close"])
    df["volume"] = df["volume"].fillna(0.0)
    dates = pd.DatetimeIndex(df.index)
    if dates.tz is not None:
        dates = dates.tz_localize(None)
    if is_us_listing(symbol):
        close_ts = (dates.normalize().tz_localize("America/New_York") + pd.Timedelta(hours=16)).tz_convert("UTC")
    else:
        close_ts = dates.normalize().tz_localize("UTC") + pd.Timedelta(days=1)
    df.index = close_ts.as_unit("ns")
    df.index.name = "ts"
    df = df[~df.index.duplicated(keep="last")].sort_index()
    bad = (df["high"] < df[["open", "close"]].max(axis=1) - 1e-9) | (df["low"] > df[["open", "close"]].min(axis=1) + 1e-9)
    if bad.any():
        df.loc[bad, "high"] = df.loc[bad, ["open", "high", "close"]].max(axis=1)
        df.loc[bad, "low"] = df.loc[bad, ["open", "low", "close"]].min(axis=1)
    return df


def session_open_ts(index: pd.DatetimeIndex, symbol: str) -> pd.DatetimeIndex:
    """Timestamp at which each daily bar opens, used to execute next-open orders.

    US listings open at 09:30 New York on the bar's trading date. For other markets
    (stamped at 00:00 UTC of the next day) the open is taken as the start of the
    trading date. Every open is forced strictly after the previous bar's close and
    strictly before its own bar's close, so the open quote can never reveal a bar early.
    """
    if is_us_listing(symbol):
        local = index.tz_convert("America/New_York")
        opens = (local.normalize() + pd.Timedelta(hours=9, minutes=30)).tz_convert("UTC")
    else:
        opens = index - pd.Timedelta(days=1)
    ns = opens.asi8.copy()
    closes = index.asi8
    prev = np.concatenate([[np.iinfo("int64").min + 1], closes[:-1]])
    ns = np.maximum(ns, prev + 1)
    if (ns >= closes).any():
        raise ValueError("A session open is not before its bar close; check bar timestamps.")
    return pd.DatetimeIndex(ns, tz="UTC").as_unit("ns")


def _download(symbol: str) -> pd.DataFrame:
    """Fetch the full daily history for a symbol from Yahoo Finance."""
    import yfinance as yf

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            raw = yf.download(symbol, period="max", interval="1d", auto_adjust=True, progress=False,
                              multi_level_index=False, threads=False)
        except Exception as exc:  # network errors, rate limits
            raise DataError("data_unavailable", f"Could not download {symbol}: {exc}",
                            "Check the network connection, then retry.") from exc
    if raw is None or raw.empty:
        raise DataError("unknown_symbol", f"No data found for symbol '{symbol}'.",
                        "Use a Yahoo Finance ticker, e.g. SPY, AAPL, ^GSPC, BTC-USD.")
    return normalize(raw, symbol)


def fetch_cached(symbol: str, refresh: bool | None = None) -> pd.DataFrame:
    """Return all cached bars for a symbol, downloading or refreshing when stale."""
    if not SYMBOL_RE.match(symbol):
        raise DataError("invalid_symbol", f"'{symbol}' is not a valid ticker.")
    path = _cache_path(symbol)
    if path.exists():
        age = time.time() - path.stat().st_mtime
        if refresh is False or (refresh is None and age < REFRESH_AFTER_S):
            return pd.read_parquet(path)
        try:
            df = _download(symbol)
        except DataError:
            return pd.read_parquet(path)  # offline: fall back to the cache
    else:
        df = _download(symbol)
    df.to_parquet(path)
    return df


def load_bars(symbol: str, start: dt.date, end: dt.date | None, warmup_bars: int = 0) -> tuple[pd.DataFrame, pd.Timestamp]:
    """Load bars for [start, end] plus ``warmup_bars`` of history before ``start``.

    Returns the bars and the UTC timestamp of the first bar inside the requested window.
    """
    df = fetch_cached(symbol.upper())
    # Bars are stamped at their close: during the trading date for US listings, or at 00:00 UTC of the
    # next day elsewhere. So the window is (start 00:00 UTC, end+1 00:00 UTC], which selects exactly
    # the bars whose trading date falls in [start, end] under both conventions.
    start_ts = pd.Timestamp(start).tz_localize("UTC")
    if end is not None:
        df = df[df.index <= pd.Timestamp(end + dt.timedelta(days=1)).tz_localize("UTC")]
    in_window = df.index[df.index > start_ts]
    if len(in_window) < 2:
        first = df.index[0].date() if len(df) else None
        last = df.index[-1].date() if len(df) else None
        raise DataError("insufficient_history", f"No bars for {symbol} in the requested range.",
                        f"Available range: {first} to {last}.")
    first_idx = df.index.get_loc(in_window[0])
    lo = max(0, first_idx - int(warmup_bars * 1.5) - 5)
    return df.iloc[lo:], in_window[0]

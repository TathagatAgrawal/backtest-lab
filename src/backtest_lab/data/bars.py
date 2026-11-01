"""Daily bar loading with a local Parquet cache (yfinance provider).

Bars are normalised so the index is the **UTC timestamp of the session close**,
which is when a daily bar becomes known. This is the convention NautilusTrader
requires for ``ts_init`` (docs/DESIGN.md pitfall P4).

Session times come from ``MARKETS``: US listings close at 16:00 New York, NSE/BSE
listings (``.NS`` / ``.BO`` and Indian indices) at 15:30 Kolkata. Early-close
sessions are still stamped at the regular close, which is conservative (a bar is
treated as known slightly later than it really was). Symbols in markets we do
not model (crypto ``BTC-USD``, FX ``EURUSD=X``, other foreign listings) are
stamped at 00:00 UTC of the *next* day, which is never earlier than their real
close: the rule can delay a bar but never leak it early.

The cache stores Yahoo's raw date-indexed frames and normalises them on read, so
changes to session rules never leave stale timestamps behind.

Yahoo data is for personal use only; this provider is for internal testing.
Prices are Yahoo's split- and dividend-adjusted series (``total_return`` mode).
"""

from __future__ import annotations

import datetime as dt
import re
import time
import warnings
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from backtest_lab.settings import data_dir

SYMBOL_RE = re.compile(r"^[A-Za-z0-9.\-^=&]{1,24}$")
REFRESH_AFTER_S = 12 * 3600


@dataclass(frozen=True)
class Market:
    """A trading venue's regular session and currency."""

    code: str
    name: str
    tz: str
    open: dt.time
    close: dt.time
    currency: str
    country: str


MARKETS: dict[str, Market] = {
    "US": Market("US", "US exchanges", "America/New_York", dt.time(9, 30), dt.time(16, 0), "USD", "United States"),
    "NSE": Market("NSE", "National Stock Exchange of India", "Asia/Kolkata", dt.time(9, 15), dt.time(15, 30), "INR", "India"),
    "BSE": Market("BSE", "BSE (Bombay Stock Exchange)", "Asia/Kolkata", dt.time(9, 15), dt.time(15, 30), "INR", "India"),
}
_US_RE = re.compile(r"\^?[A-Z]{1,6}(-[A-Z]{1,2})?")
_INDIAN_INDEX_PREFIXES = ("^NSE", "^CNX", "^NIFTY", "^BSE", "^INDIAVIX")


class DataError(Exception):
    """Raised when bars cannot be obtained; ``code`` is a stable machine-readable reason."""

    def __init__(self, code: str, message: str, hint: str | None = None):
        """Store the error code, message and optional hint."""
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint


def market_for(symbol: str) -> Market | None:
    """The modelled market of a Yahoo ticker, or None when its session times are unknown."""
    s = symbol.upper()
    if s.endswith(".NS"):
        return MARKETS["NSE"]
    if s.endswith(".BO"):
        return MARKETS["BSE"]
    if s.startswith(_INDIAN_INDEX_PREFIXES):
        return MARKETS["BSE"] if s.startswith("^BSE") else MARKETS["NSE"]
    if _US_RE.fullmatch(s):
        return MARKETS["US"]
    return None


def is_us_listing(symbol: str) -> bool:
    """True for US tickers and US ^indices."""
    m = market_for(symbol)
    return m is not None and m.code == "US"


def _local_times(dates: pd.DatetimeIndex, market: Market, at: dt.time) -> pd.DatetimeIndex:
    """UTC timestamps of a local wall-clock time on each trading date."""
    local = dates.normalize().tz_localize(market.tz) + pd.Timedelta(hours=at.hour, minutes=at.minute)
    return local.tz_convert("UTC")


def normalize(df: pd.DataFrame, symbol: str = "SPY") -> pd.DataFrame:
    """Convert a date-indexed OHLCV frame to close-timestamped, validated bars."""
    df = df.rename(columns=str.lower)[["open", "high", "low", "close", "volume"]].astype("float64")
    df = df.dropna(subset=["open", "high", "low", "close"])
    df["volume"] = df["volume"].fillna(0.0)
    dates = pd.DatetimeIndex(df.index)
    if dates.tz is not None:
        dates = dates.tz_localize(None)
    market = market_for(symbol)
    if market is not None:
        close_ts = _local_times(dates, market, market.close)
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

    Modelled markets open at their local session open on the bar's trading date.
    For other markets (stamped at 00:00 UTC of the next day) the open is taken as
    the start of the trading date. Every open is forced strictly after the previous
    bar's close and strictly before its own bar's close, so the open quote can never
    reveal a bar early.
    """
    market = market_for(symbol)
    if market is not None:
        dates = index.tz_convert(market.tz).tz_localize(None).normalize()
        opens = _local_times(dates, market, market.open)
    else:
        opens = index - pd.Timedelta(days=1)
    ns = opens.asi8.copy()
    closes = index.asi8
    prev = np.concatenate([[np.iinfo("int64").min + 1], closes[:-1]])
    ns = np.maximum(ns, prev + 1)
    if (ns >= closes).any():
        raise ValueError("A session open is not before its bar close; check bar timestamps.")
    return pd.DatetimeIndex(ns, tz="UTC").as_unit("ns")


def _cache_path(symbol: str) -> Path:
    """Return the Parquet cache file holding a symbol's raw daily frame."""
    safe = symbol.upper().replace("^", "_IDX_").replace("=", "_EQ_").replace("&", "_AND_")
    path = data_dir() / "bars" / "yfinance" / "raw_1d" / f"{safe}.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _download(symbol: str) -> pd.DataFrame:
    """Fetch the full raw daily history for a symbol from Yahoo Finance (date-indexed)."""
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
                        "Search for the symbol, or use a Yahoo Finance ticker such as SPY, AAPL, RELIANCE.NS or ^NSEI.")
    raw = raw.rename(columns=str.lower)[["open", "high", "low", "close", "volume"]]
    raw.index = pd.DatetimeIndex(raw.index).tz_localize(None) if pd.DatetimeIndex(raw.index).tz is not None else raw.index
    return raw


def fetch_cached(symbol: str, refresh: bool | None = None) -> pd.DataFrame:
    """Return all bars for a symbol (normalised), downloading or refreshing the raw cache when stale."""
    if not SYMBOL_RE.match(symbol):
        raise DataError("invalid_symbol", f"'{symbol}' is not a valid ticker.")
    path = _cache_path(symbol)
    if path.exists():
        age = time.time() - path.stat().st_mtime
        if refresh is False or (refresh is None and age < REFRESH_AFTER_S):
            return normalize(pd.read_parquet(path), symbol)
        try:
            raw = _download(symbol)
        except DataError:
            return normalize(pd.read_parquet(path), symbol)  # offline: fall back to the cache
    else:
        raw = _download(symbol)
    raw.to_parquet(path)
    return normalize(raw, symbol)


def load_bars(symbol: str, start: dt.date, end: dt.date | None, warmup_bars: int = 0) -> tuple[pd.DataFrame, pd.Timestamp]:
    """Load bars for [start, end] plus ``warmup_bars`` of history before ``start``.

    Returns the bars and the UTC timestamp of the first bar inside the requested window.
    """
    df = fetch_cached(symbol.upper())
    # Bars are stamped at their close: during the trading date for modelled markets (US and India
    # close well before 24:00 UTC), or at 00:00 UTC of the next day elsewhere. So the window
    # (start 00:00 UTC, end+1 00:00 UTC] selects exactly the bars whose trading date is in [start, end].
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

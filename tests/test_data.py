"""Tests for bar normalisation and date-window selection."""

import datetime as dt

import pandas as pd

from backtest_lab.data import bars as bars_mod


def _daily(dates: list[str]) -> pd.DataFrame:
    """A date-indexed OHLCV frame like yfinance returns."""
    idx = pd.DatetimeIndex(dates)
    return pd.DataFrame({"Open": 1.0, "High": 1.0, "Low": 1.0, "Close": 1.0, "Volume": 1.0}, index=idx)


def test_close_timestamps_by_market():
    """US listings close at 16:00 New York; other markets are stamped at 00:00 UTC of the next day."""
    us = bars_mod.normalize(_daily(["2024-01-02", "2024-07-01"]), "SPY")
    assert list(us.index) == [pd.Timestamp("2024-01-02 21:00", tz="UTC"), pd.Timestamp("2024-07-01 20:00", tz="UTC")]
    crypto = bars_mod.normalize(_daily(["2024-01-02"]), "BTC-USD")
    assert crypto.index[0] == pd.Timestamp("2024-01-03 00:00", tz="UTC")


def test_window_selects_trading_dates_for_both_conventions(monkeypatch):
    """[start, end] selects exactly the bars whose trading date is in range, for US and non-US symbols."""
    dates = ["2024-01-01", "2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05"]
    data = {"SPY": bars_mod.normalize(_daily(dates), "SPY"), "BTC-USD": bars_mod.normalize(_daily(dates), "BTC-USD")}
    monkeypatch.setattr(bars_mod, "fetch_cached", lambda s, refresh=None: data[s])
    for symbol, label in [("SPY", lambda ts: ts.tz_convert("America/New_York").date()),
                          ("BTC-USD", lambda ts: (ts - pd.Timedelta(days=1)).date())]:
        df, first = bars_mod.load_bars(symbol, dt.date(2024, 1, 2), dt.date(2024, 1, 4))
        window = df[df.index >= first]
        assert [label(ts) for ts in window.index] == [dt.date(2024, 1, d) for d in (2, 3, 4)], symbol

"""Tests for bar normalisation and date-window selection."""

import datetime as dt

import pandas as pd

from backtest_lab.data import bars as bars_mod


def _daily(dates: list[str]) -> pd.DataFrame:
    """A date-indexed OHLCV frame like yfinance returns."""
    idx = pd.DatetimeIndex(dates)
    return pd.DataFrame({"Open": 1.0, "High": 1.0, "Low": 1.0, "Close": 1.0, "Volume": 1.0}, index=idx)


def test_close_timestamps_by_market():
    """US closes 16:00 New York, NSE/BSE 15:30 Kolkata; unmodelled markets are stamped 00:00 UTC next day."""
    us = bars_mod.normalize(_daily(["2024-01-02", "2024-07-01"]), "SPY")
    assert list(us.index) == [pd.Timestamp("2024-01-02 21:00", tz="UTC"), pd.Timestamp("2024-07-01 20:00", tz="UTC")]
    crypto = bars_mod.normalize(_daily(["2024-01-02"]), "BTC-USD")
    assert crypto.index[0] == pd.Timestamp("2024-01-03 00:00", tz="UTC")
    nse = bars_mod.normalize(_daily(["2024-01-02"]), "RELIANCE.NS")
    assert nse.index[0] == pd.Timestamp("2024-01-02 10:00", tz="UTC")  # 15:30 IST
    assert bars_mod.normalize(_daily(["2024-01-02"]), "^NSEI").index[0] == nse.index[0]
    assert bars_mod.normalize(_daily(["2024-01-02"]), "BRK-B").index[0] == us.index[0]


def test_session_opens_by_market():
    """Opens are 09:30 New York for US, 09:15 Kolkata for NSE, and always between consecutive closes."""
    us = bars_mod.normalize(_daily(["2024-01-02", "2024-01-03"]), "SPY")
    assert list(bars_mod.session_open_ts(us.index, "SPY")) == [pd.Timestamp("2024-01-02 14:30", tz="UTC"),
                                                                pd.Timestamp("2024-01-03 14:30", tz="UTC")]
    nse = bars_mod.normalize(_daily(["2024-01-02", "2024-01-03"]), "TCS.NS")
    assert bars_mod.session_open_ts(nse.index, "TCS.NS")[1] == pd.Timestamp("2024-01-03 03:45", tz="UTC")
    btc = bars_mod.normalize(_daily(["2024-01-02", "2024-01-03"]), "BTC-USD")
    opens = bars_mod.session_open_ts(btc.index, "BTC-USD")
    assert btc.index[0] < opens[1] < btc.index[1]


def test_window_selects_trading_dates_for_both_conventions(monkeypatch):
    """[start, end] selects exactly the bars whose trading date is in range, for US and non-US symbols."""
    dates = ["2024-01-01", "2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05"]
    data = {s: bars_mod.normalize(_daily(dates), s) for s in ("SPY", "BTC-USD", "INFY.NS")}
    monkeypatch.setattr(bars_mod, "fetch_cached", lambda s, refresh=None: data[s])
    for symbol, label in [("SPY", lambda ts: ts.tz_convert("America/New_York").date()),
                          ("INFY.NS", lambda ts: ts.tz_convert("Asia/Kolkata").date()),
                          ("BTC-USD", lambda ts: (ts - pd.Timedelta(days=1)).date())]:
        df, first = bars_mod.load_bars(symbol, dt.date(2024, 1, 2), dt.date(2024, 1, 4))
        window = df[df.index >= first]
        assert [label(ts) for ts in window.index] == [dt.date(2024, 1, d) for d in (2, 3, 4)], symbol

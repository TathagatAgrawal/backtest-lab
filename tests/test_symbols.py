"""Symbol directory parsing and fuzzy search (offline, with sample exchange files)."""

import pytest

from backtest_lab.symbols import directory as dmod
from backtest_lab.symbols.directory import BUILTIN, Directory, Security, parse_nasdaq, parse_nse_equity, parse_nse_etf
from backtest_lab.symbols.info import symbol_currency, symbol_info

NASDAQ = """Symbol|Security Name|Market Category|Test Issue|Financial Status|Round Lot Size|ETF|NextShares
AAPL|Apple Inc. - Common Stock|Q|N|N|100|N|N
QQQ|Invesco QQQ Trust, Series 1|G|N|N|100|Y|N
ZZZT|Test Co - Common Stock|Q|Y|N|100|N|N
ABCDW|ABC Corp - Warrants|Q|N|N|100|N|N
File Creation Time: 1101202612:00|||||||
"""
OTHER = """ACT Symbol|Security Name|Exchange|CQS Symbol|ETF|Round Lot Size|Test Issue|NASDAQ Symbol
APLE|Apple Hospitality REIT, Inc. Common Shares|N|APLE|N|100|N|APLE
BRK.B|Berkshire Hathaway Inc. New Common Stock|N|BRK.B|N|100|N|BRK=B
SPY|SPDR S&P 500 ETF Trust|P|SPY|Y|100|N|SPY
"""
NSE_EQ = """SYMBOL,NAME OF COMPANY, SERIES, DATE OF LISTING, PAID UP VALUE, MARKET LOT, ISIN NUMBER, FACE VALUE
RELIANCE,Reliance Industries Limited,EQ,29-NOV-1995,10,1,INE002A01018,10
TCS,Tata Consultancy Services Limited,EQ,25-AUG-2004,1,1,INE467B01029,1
TATAMOTORS,Tata Motors Limited,EQ,22-JUL-1998,2,1,INE155A01022,2
SOMEDEBT,Some Debt Instrument,N1,01-JAN-2020,10,1,INE000000000,10
"""
NSE_ETF = """Symbol,Underlying Asset,SecurityName,DateofListing,MarketLot,ISINNumber,FaceValue,ETF Underlying,Underlying Key
NIFTYBEES,Nifty 50,NIPINDETFNIFTYBEES,08-Jan-02,1,INF204KB14I2,1,EQUITY,Nifty 50
"""


@pytest.fixture
def directory(tmp_path, monkeypatch):
    """A directory filled from the sample files (no network)."""
    monkeypatch.setenv("BACKTEST_LAB_DATA_DIR", str(tmp_path))
    d = Directory(tmp_path / "symbols.db")
    d.upsert([Security(*row, source="builtin") for row in BUILTIN])
    d.upsert(parse_nasdaq(NASDAQ, other=False) + parse_nasdaq(OTHER, other=True))
    d.upsert(parse_nse_equity(NSE_EQ) + parse_nse_etf(NSE_ETF))
    monkeypatch.setattr(dmod, "_DIRECTORY", d)
    monkeypatch.setattr(dmod, "data_dir", lambda: tmp_path)
    return d


def test_parsing_filters_and_normalises(directory):
    """Test issues, warrants and non-equity NSE series are dropped; names and symbols are cleaned."""
    assert directory.get("ZZZT") is None and directory.get("ABCDW") is None and directory.get("SOMEDEBT.NS") is None
    assert directory.get("AAPL").name == "Apple Inc." and directory.get("AAPL").exchange == "NASDAQ"
    brk = directory.get("BRK-B")  # Yahoo uses '-' for share classes
    assert brk is not None and brk.exchange == "NYSE"
    rel = directory.get("RELIANCE.NS")
    assert rel.currency == "INR" and rel.country == "India" and rel.isin == "INE002A01018"
    assert directory.get("NIFTYBEES.NS").type == "ETF" and directory.get("SPY").type == "ETF"


@pytest.mark.parametrize(
    "query, first",
    [("AAPL", "AAPL"), ("aapl", "AAPL"), ("apple", "AAPL"), ("appel", "AAPL"), ("reliance", "RELIANCE.NS"),
     ("RELIANCE", "RELIANCE.NS"), ("tata consultancy", "TCS.NS"), ("tcs", "TCS.NS"), ("berkshire", "BRK-B"),
     ("nifty", "^NSEI"), ("s&p 500", "^GSPC"), ("sensex", "^BSESN")],
)
def test_search_ranking(directory, query, first):
    """Exact symbols, typos and partial company names find the expected security first."""
    results = directory.search(query, limit=5)
    assert results and results[0]["symbol"] == first, [r["symbol"] for r in results]


def test_search_market_filter_and_fields(directory):
    """Market filter limits results; each result carries display fields."""
    res = directory.search("tata", market="IN")
    assert res and all(r["country"] == "India" for r in res)
    r = directory.search("TCS")[0]
    assert {"symbol", "name", "exchange", "type", "currency", "country", "market"} <= set(r)
    assert r["market"] == "NSE" and r["currency"] == "INR"


def test_symbol_info_offline_and_currency(directory):
    """Offline details come from the directory and the market session table."""
    info = symbol_info("TCS.NS", online=False)
    assert info["name"].startswith("Tata Consultancy") and info["currency"] == "INR"
    assert info["session"] == {"timezone": "Asia/Kolkata", "open": "09:15", "close": "15:30",
                               "venue": "National Stock Exchange of India"}
    assert symbol_currency("RELIANCE.NS", online=False) == "INR"
    assert symbol_currency("AAPL", online=False) == "USD"
    assert symbol_currency("BTC-USD", online=False) == "USD"


def test_yahoo_search_is_cached(monkeypatch, directory):
    """Repeated online searches for the same query hit Yahoo once."""
    from backtest_lab.symbols import info

    calls = []
    monkeypatch.setattr(info, "_yahoo_search_uncached", lambda q, limit: calls.append(q) or [])
    info._SEARCH_CACHE.clear()
    info.yahoo_search("zzqx")
    info.yahoo_search("ZZQX ")
    assert calls == ["zzqx"]

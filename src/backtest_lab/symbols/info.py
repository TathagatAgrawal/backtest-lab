"""Per-symbol details (name, exchange, sector, market cap, currency, ...) and Yahoo search fallback.

Details come from the local directory plus Yahoo Finance's quote summary, cached in
``symbols.db`` for a week. Everything degrades gracefully offline: search uses the
local directory only, and details fall back to the directory row.
"""

from __future__ import annotations

import json
import logging
import time
import warnings
from typing import Any

from backtest_lab.data.bars import market_for
from backtest_lab.symbols.directory import Security, get_directory

log = logging.getLogger(__name__)
INFO_TTL_S = 7 * 24 * 3600
INFO_FIELDS = {
    "longName": "name",
    "currency": "currency",
    "fullExchangeName": "exchange",
    "quoteType": "type",
    "sector": "sector",
    "industry": "industry",
    "country": "country",
    "marketCap": "market_cap",
    "website": "website",
    "longBusinessSummary": "description",
    "fiftyTwoWeekLow": "week52_low",
    "fiftyTwoWeekHigh": "week52_high",
    "trailingPE": "pe_ratio",
    "dividendYield": "dividend_yield",
    "beta": "beta",
    "averageVolume": "avg_volume",
    "exchangeTimezoneName": "timezone",
}
YAHOO_TYPES = {"EQUITY": "EQUITY", "ETF": "ETF", "INDEX": "INDEX", "CRYPTOCURRENCY": "CRYPTO", "MUTUALFUND": "FUND",
               "CURRENCY": "FX", "FUTURE": "FUTURE"}


_SEARCH_CACHE: dict[str, tuple[float, list[dict]]] = {}
SEARCH_CACHE_TTL_S = 3600


def yahoo_search(query: str, limit: int = 8) -> list[dict]:
    """Search Yahoo Finance (online), cached for an hour per query. New results join the local directory."""
    key = f"{query.strip().lower()}|{limit}"
    hit = _SEARCH_CACHE.get(key)
    if hit and time.time() - hit[0] < SEARCH_CACHE_TTL_S:
        return hit[1]
    results = _yahoo_search_uncached(query, limit)
    if len(_SEARCH_CACHE) > 2000:
        _SEARCH_CACHE.clear()
    _SEARCH_CACHE[key] = (time.time(), results)
    return results


def _yahoo_search_uncached(query: str, limit: int) -> list[dict]:
    """Call Yahoo's search endpoint and map quotes to directory rows."""
    import yfinance as yf

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            quotes = yf.Search(query, max_results=limit, news_count=0).quotes
    except Exception as exc:
        log.info("Yahoo search failed: %s", exc)
        return []
    found = []
    for q in quotes:
        sym = q.get("symbol")
        if not sym or q.get("quoteType") not in YAHOO_TYPES:
            continue
        market = market_for(sym)
        found.append(Security(
            symbol=sym.upper(),
            name=q.get("longname") or q.get("shortname") or sym,
            exchange=q.get("exchDisp") or q.get("exchange") or "",
            type=YAHOO_TYPES[q["quoteType"]],
            currency=market.currency if market else "",
            country=market.country if market else "",
            source="yahoo",
        ))
    if found:
        known = {s.symbol for s in found if get_directory().get(s.symbol) is not None}
        get_directory().upsert([s for s in found if s.symbol not in known])
    return [{**s.as_dict(), "score": 100.0} for s in found]


def search_symbols(query: str, limit: int = 12, market: str | None = None, online: bool = True) -> list[dict]:
    """Local fuzzy search, topped up from Yahoo when local results are few or weak."""
    directory = get_directory()
    results = directory.search(query, limit=limit, market=market)
    weak = len(results) < 3 or results[0]["score"] < 90
    if online and weak and len(query.strip()) >= 2:
        seen = {r["symbol"] for r in results}
        for r in yahoo_search(query):
            if r["symbol"] in seen:
                continue
            if market == "US" and r["country"] != "United States":
                continue
            if market == "IN" and r["country"] != "India":
                continue
            results.append(r)
        results = results[:limit]
    return results


def _cached_info(symbol: str) -> dict | None:
    """Cached Yahoo details if fresh."""
    with get_directory()._conn() as c:
        row = c.execute("SELECT json, fetched_at FROM info_cache WHERE symbol = ?", (symbol,)).fetchone()
    if row and time.time() - row[1] < INFO_TTL_S:
        return json.loads(row[0])
    return None


def _fetch_info(symbol: str) -> dict | None:
    """Fetch details from Yahoo and cache them; None when offline or unknown."""
    import yfinance as yf

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            raw = yf.Ticker(symbol).info or {}
    except Exception as exc:
        log.info("Yahoo info failed for %s: %s", symbol, exc)
        return None
    if not raw or raw.get("quoteType") in (None, "NONE"):
        return None
    info = {ours: raw.get(theirs) for theirs, ours in INFO_FIELDS.items() if raw.get(theirs) is not None}
    if "type" in info:
        info["type"] = YAHOO_TYPES.get(info["type"], info["type"])
    if isinstance(info.get("description"), str) and len(info["description"]) > 700:
        info["description"] = info["description"][:700].rsplit(" ", 1)[0] + "…"
    with get_directory()._conn() as c:
        c.execute("INSERT OR REPLACE INTO info_cache VALUES (?,?,?)", (symbol, json.dumps(info), time.time()))
    return info


def symbol_info(symbol: str, online: bool = True) -> dict[str, Any]:
    """Merged details for a symbol: directory row, cached/online Yahoo details and market session."""
    symbol = symbol.upper()
    out: dict[str, Any] = {"symbol": symbol}
    sec = get_directory().get(symbol)
    if sec is not None:
        out.update({k: v for k, v in sec.as_dict().items() if v})
    details = _cached_info(symbol) or (_fetch_info(symbol) if online else None)
    if details:
        out.update({k: v for k, v in details.items() if v not in (None, "")})
    market = market_for(symbol)
    if market is not None:
        out["market"] = market.code
        out["session"] = {"timezone": market.tz, "open": market.open.strftime("%H:%M"),
                          "close": market.close.strftime("%H:%M"), "venue": market.name}
        out.setdefault("currency", market.currency)
        out.setdefault("country", market.country)
    out["found"] = sec is not None or bool(details)
    return out


def symbol_currency(symbol: str, online: bool = True) -> str:
    """Trading currency of a symbol: modelled market, then directory, then Yahoo details, else USD."""
    market = market_for(symbol)
    if market is not None:
        return market.currency
    sec = get_directory().get(symbol)
    if sec is not None and sec.currency:
        return sec.currency
    info = _cached_info(symbol.upper()) or (_fetch_info(symbol.upper()) if online else None)
    return (info or {}).get("currency") or "USD"

"""Local directory of tradable securities, with fuzzy search.

Sources (free, official symbol files, refreshed weekly in the background):

* Nasdaq Trader ``nasdaqlisted.txt`` and ``otherlisted.txt``: every US-listed stock
  and ETF (NASDAQ, NYSE, NYSE American, NYSE Arca, Cboe).
* NSE ``EQUITY_L.csv`` and ``eq_etfseclist.csv``: Indian equities and ETFs (``.NS``).
* A short built-in list of major indices and crypto pairs.

Anything else (e.g. BSE ``.BO`` listings, other countries) is found through Yahoo's
search when online, and added to the directory so it is searchable offline later.
"""

from __future__ import annotations

import csv
import io
import logging
import re
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from rapidfuzz import fuzz, process

from backtest_lab.data.bars import market_for
from backtest_lab.settings import data_dir

log = logging.getLogger(__name__)

REFRESH_AFTER_S = 7 * 24 * 3600
USER_AGENT = "Mozilla/5.0 (backtest-lab symbol directory)"
NASDAQ_LISTED = "https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt"
OTHER_LISTED = "https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt"
NSE_EQUITY = "https://archives.nseindia.com/content/equities/EQUITY_L.csv"
NSE_ETF = "https://archives.nseindia.com/content/equities/eq_etfseclist.csv"
OTHER_EXCHANGES = {"A": "NYSE American", "N": "NYSE", "P": "NYSE Arca", "Z": "Cboe BZX", "V": "IEX"}
SKIP_NAME = re.compile(r"\b(warrants?|rights?|units?|subordinated|notes? due|debentures?)\b", re.I)
NAME_SUFFIX = re.compile(r"\s*-?\s*(Class [A-Z] )?(Common Stock|Ordinary Shares|Common Shares|Shares of Beneficial Interest)\s*$", re.I)

BUILTIN = [
    ("^GSPC", "S&P 500", "Index", "INDEX", "USD", "United States"),
    ("^NDX", "Nasdaq-100", "Index", "INDEX", "USD", "United States"),
    ("^DJI", "Dow Jones Industrial Average", "Index", "INDEX", "USD", "United States"),
    ("^RUT", "Russell 2000", "Index", "INDEX", "USD", "United States"),
    ("^VIX", "CBOE Volatility Index", "Index", "INDEX", "USD", "United States"),
    ("^NSEI", "NIFTY 50", "NSE", "INDEX", "INR", "India"),
    ("^NSEBANK", "NIFTY Bank", "NSE", "INDEX", "INR", "India"),
    ("^CNXIT", "NIFTY IT", "NSE", "INDEX", "INR", "India"),
    ("^BSESN", "S&P BSE SENSEX", "BSE", "INDEX", "INR", "India"),
    ("BTC-USD", "Bitcoin (USD)", "Crypto", "CRYPTO", "USD", ""),
    ("ETH-USD", "Ethereum (USD)", "Crypto", "CRYPTO", "USD", ""),
]


@dataclass
class Security:
    """One searchable security."""

    symbol: str
    name: str
    exchange: str
    type: str  # EQUITY | ETF | INDEX | CRYPTO | ...
    currency: str
    country: str
    source: str
    isin: str | None = None

    def as_dict(self) -> dict:
        """JSON-friendly representation, including the modelled market if any."""
        m = market_for(self.symbol)
        return {"symbol": self.symbol, "name": self.name, "exchange": self.exchange, "type": self.type,
                "currency": self.currency, "country": self.country, "isin": self.isin,
                "market": m.code if m else None}


def _http_get(url: str, timeout: float = 30) -> str:
    """Download a text file."""
    import urllib.request

    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - fixed https URLs
        return resp.read().decode("utf-8", errors="replace")


def _clean_name(name: str) -> str:
    """Drop share-class boilerplate such as ' - Common Stock'."""
    return NAME_SUFFIX.sub("", name.strip()).strip(" -,") or name.strip()


def parse_nasdaq(text: str, other: bool) -> list[Security]:
    """Parse a Nasdaq Trader symbol directory file."""
    rows = list(csv.DictReader(io.StringIO(text), delimiter="|"))
    out = []
    for r in rows:
        sym = (r.get("ACT Symbol") if other else r.get("Symbol")) or ""
        name = r.get("Security Name") or ""
        if not sym or sym.startswith("File Creation") or r.get("Test Issue") == "Y" or "$" in sym:
            continue
        if SKIP_NAME.search(name):
            continue
        etf = r.get("ETF") == "Y"
        exchange = OTHER_EXCHANGES.get(r.get("Exchange", ""), "US") if other else "NASDAQ"
        out.append(Security(sym.replace(".", "-"), _clean_name(name), exchange, "ETF" if etf else "EQUITY",
                            "USD", "United States", "nasdaqtrader"))
    return out


def parse_nse_equity(text: str) -> list[Security]:
    """Parse NSE's EQUITY_L.csv (main-board and trade-to-trade series)."""
    reader = csv.DictReader(io.StringIO(text))
    reader.fieldnames = [f.strip() for f in reader.fieldnames or []]
    out = []
    for r in reader:
        r = {k.strip(): (v or "").strip() for k, v in r.items() if k}
        if r.get("SERIES") not in ("EQ", "BE", "BZ", "SM", "ST"):
            continue
        out.append(Security(f"{r['SYMBOL']}.NS", r["NAME OF COMPANY"], "NSE", "EQUITY", "INR", "India", "nse",
                            r.get("ISIN NUMBER") or None))
    return out


def parse_nse_etf(text: str) -> list[Security]:
    """Parse NSE's ETF list."""
    reader = csv.DictReader(io.StringIO(text))
    reader.fieldnames = [f.strip() for f in reader.fieldnames or []]
    out = []
    for r in reader:
        r = {k.strip(): (v or "").strip() for k, v in r.items() if k}
        sym = r.get("Symbol")
        if not sym:
            continue
        underlying = r.get("Underlying Asset") or r.get("Underlying Key") or ""
        name = underlying if len(underlying) > 15 else f"{r.get('SecurityName', sym)} ({underlying} ETF)"
        out.append(Security(f"{sym}.NS", name, "NSE", "ETF", "INR", "India", "nse", r.get("ISINNumber") or None))
    return out


class Directory:
    """SQLite-backed security directory with an in-memory fuzzy index."""

    def __init__(self, path: Path | None = None):
        """Open (and create) the directory database."""
        self.path = path or (data_dir() / "symbols.db")
        self._lock = threading.RLock()
        self._index: tuple[list[Security], list[str], np.ndarray] | None = None
        self.refreshing = False
        with self._conn() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS securities (
                symbol TEXT PRIMARY KEY, name TEXT, exchange TEXT, type TEXT, currency TEXT, country TEXT,
                source TEXT, isin TEXT)""")
            c.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
            c.execute("CREATE TABLE IF NOT EXISTS info_cache (symbol TEXT PRIMARY KEY, json TEXT, fetched_at REAL)")

    def _conn(self) -> sqlite3.Connection:
        """New SQLite connection (one per call; safe across threads)."""
        return sqlite3.connect(self.path, timeout=30)

    # Building ---------------------------------------------------------------------------------
    def upsert(self, securities: list[Security], replace_source: str | None = None) -> None:
        """Insert or update securities; optionally drop stale rows from the same source first."""
        with self._lock, self._conn() as c:
            if replace_source:
                c.execute("DELETE FROM securities WHERE source = ?", (replace_source,))
            c.executemany(
                "INSERT OR REPLACE INTO securities VALUES (?,?,?,?,?,?,?,?)",
                [(s.symbol, s.name, s.exchange, s.type, s.currency, s.country, s.source, s.isin) for s in securities],
            )
        self._index = None

    def refresh(self) -> dict[str, int]:
        """Download all sources; each source that fails keeps its previous rows."""
        counts: dict[str, int] = {}
        self.upsert([Security(*row, source="builtin") for row in BUILTIN], replace_source="builtin")
        counts["builtin"] = len(BUILTIN)
        try:
            us = parse_nasdaq(_http_get(NASDAQ_LISTED), other=False) + parse_nasdaq(_http_get(OTHER_LISTED), other=True)
            self.upsert(us, replace_source="nasdaqtrader")
            counts["us"] = len(us)
        except Exception as exc:  # network or format errors must not break the app
            log.warning("US symbol directory refresh failed: %s", exc)
        try:
            nse = parse_nse_equity(_http_get(NSE_EQUITY)) + parse_nse_etf(_http_get(NSE_ETF))
            self.upsert(nse, replace_source="nse")
            counts["nse"] = len(nse)
        except Exception as exc:
            log.warning("NSE symbol directory refresh failed: %s", exc)
        with self._conn() as c:
            c.execute("INSERT OR REPLACE INTO meta VALUES ('refreshed_at', ?)", (str(time.time()),))
        return counts

    def ensure_fresh(self, background: bool = True) -> None:
        """Refresh when empty or older than a week (in a daemon thread by default)."""
        with self._conn() as c:
            row = c.execute("SELECT value FROM meta WHERE key='refreshed_at'").fetchone()
        stale = row is None or time.time() - float(row[0]) > REFRESH_AFTER_S
        if not stale or self.refreshing:
            return

        def work() -> None:
            """Run the refresh and clear the flag."""
            self.refreshing = True
            try:
                counts = self.refresh()
                log.info("Symbol directory refreshed: %s", counts)
            finally:
                self.refreshing = False

        if background:
            threading.Thread(target=work, name="symbol-directory-refresh", daemon=True).start()
        else:
            work()

    def count(self) -> int:
        """Number of securities in the directory."""
        with self._conn() as c:
            return c.execute("SELECT COUNT(*) FROM securities").fetchone()[0]

    def get(self, symbol: str) -> Security | None:
        """Look up one security by its Yahoo symbol."""
        with self._conn() as c:
            row = c.execute("SELECT * FROM securities WHERE symbol = ?", (symbol.upper(),)).fetchone()
        return Security(*row) if row else None

    # Search ---------------------------------------------------------------------------------------
    def _load_index(self) -> tuple[list[Security], list[str], np.ndarray]:
        """Load all securities into memory for fuzzy matching (rebuilt after updates)."""
        with self._lock:
            if self._index is None:
                with self._conn() as c:
                    rows = [Security(*r) for r in c.execute("SELECT * FROM securities")]
                names = [r.name.lower() for r in rows]
                bases = np.array([r.symbol.split(".")[0].lstrip("^").upper() for r in rows], dtype=str)
                self._index = (rows, names, bases)
            return self._index

    def search(self, query: str, limit: int = 12, market: str | None = None) -> list[dict]:
        """Fuzzy search on symbol and company name.

        Ranking: exact name or symbol (with or without suffix such as ``.NS``), then
        whole-word name prefixes, then symbol prefixes (shorter first), then fuzzy name
        matches (rapidfuzz WRatio). ``market`` filters to "US" or "IN".
        """
        q = query.strip()
        if not q:
            return []
        rows, names, bases = self._load_index()
        qu = q.upper().lstrip("^")
        qu_base = qu.split(".")[0]
        scores: dict[int, float] = {}
        for i in np.flatnonzero(bases == qu_base):
            scores[i] = 200.0 + (5 if rows[i].symbol.upper().lstrip("^") == qu else 0)
        if len(qu_base) <= 12:
            prefix = np.flatnonzero(np.char.startswith(bases, qu_base))
            for i in prefix:
                scores.setdefault(i, 150.0 - min(len(bases[i]) - len(qu_base), 40))
        ql = q.lower()
        for _, score, i in process.extract(ql, names, scorer=fuzz.WRatio, limit=60, score_cutoff=70):
            if names[i] == ql:
                score = 220.0  # exact name, e.g. "nifty 50"
            elif names[i].startswith(ql + " "):
                score = 160.0  # whole-word prefix, e.g. "nifty" -> "nifty 50", "nifty bank"
            elif names[i].startswith(ql):
                score += 8
            scores[i] = max(scores.get(i, 0.0), score)
        ranked = sorted(scores.items(), key=lambda kv: (-kv[1], len(rows[kv[0]].name)))
        out = []
        for i, score in ranked:
            sec = rows[i]
            if market == "US" and sec.country != "United States":
                continue
            if market == "IN" and sec.country != "India":
                continue
            out.append({**sec.as_dict(), "score": round(float(score), 1)})
            if len(out) >= limit:
                break
        return out


_DIRECTORY: Directory | None = None
_DIR_LOCK = threading.Lock()


def get_directory() -> Directory:
    """Process-wide directory instance."""
    global _DIRECTORY
    with _DIR_LOCK:
        if _DIRECTORY is None or _DIRECTORY.path != data_dir() / "symbols.db":
            _DIRECTORY = Directory()
        return _DIRECTORY

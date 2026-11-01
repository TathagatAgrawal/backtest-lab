"""Performance metrics from library implementations (docs/DESIGN.md §11).

Return and risk metrics come from empyrical-reloaded, computed on the
mark-to-market daily equity curve. Trade statistics use NautilusTrader's PnL
statistics where it provides them. Values marked ``custom`` are simple
arithmetic with no library equivalent, isolated here.
"""

from __future__ import annotations

import math
import warnings

import empyrical as ep
import numpy as np
import pandas as pd

METRIC_INFO: dict[str, dict] = {
    "total_return": {"label": "Total return", "fmt": "pct", "source": "empyrical", "group": "Returns"},
    "cagr": {"label": "CAGR", "fmt": "pct", "source": "empyrical", "group": "Returns"},
    "volatility_ann": {"label": "Volatility (ann.)", "fmt": "pct", "source": "empyrical", "group": "Risk"},
    "sharpe": {"label": "Sharpe", "fmt": "num", "source": "empyrical", "group": "Returns"},
    "sortino": {"label": "Sortino", "fmt": "num", "source": "empyrical", "group": "Returns"},
    "max_drawdown": {"label": "Max drawdown", "fmt": "pct", "source": "empyrical", "group": "Risk"},
    "max_drawdown_days": {"label": "Longest drawdown (days)", "fmt": "int", "source": "custom", "group": "Risk"},
    "calmar": {"label": "Calmar", "fmt": "num", "source": "empyrical", "group": "Risk"},
    "trades": {"label": "Trades", "fmt": "int", "source": "nautilus", "group": "Trades"},
    "win_rate": {"label": "Win rate", "fmt": "pct", "source": "nautilus", "group": "Trades"},
    "profit_factor": {"label": "Profit factor", "fmt": "num", "source": "custom", "group": "Trades"},
    "expectancy": {"label": "Expectancy ($/trade)", "fmt": "money", "source": "nautilus", "group": "Trades"},
    "avg_win": {"label": "Average win ($)", "fmt": "money", "source": "nautilus", "group": "Trades"},
    "avg_loss": {"label": "Average loss ($)", "fmt": "money", "source": "nautilus", "group": "Trades"},
    "avg_trade_return": {"label": "Average trade return", "fmt": "pct", "source": "custom", "group": "Trades"},
    "avg_bars_held": {"label": "Average bars held", "fmt": "num", "source": "custom", "group": "Trades"},
    "exposure": {"label": "Time in market", "fmt": "pct", "source": "custom", "group": "Trades"},
    "commission_total": {"label": "Commissions paid ($)", "fmt": "money", "source": "nautilus", "group": "Trades"},
    "final_equity": {"label": "Final equity ($)", "fmt": "money", "source": "nautilus", "group": "Returns"},
    "alpha": {"label": "Alpha (ann.)", "fmt": "pct", "source": "empyrical", "group": "Benchmark"},
    "beta": {"label": "Beta", "fmt": "num", "source": "empyrical", "group": "Benchmark"},
}


def _clean(x: float | None) -> float | None:
    """Turn NaN/inf into None so results serialise to JSON."""
    if x is None:
        return None
    x = float(x)
    return x if math.isfinite(x) else None


def daily_returns(equity: pd.Series) -> pd.Series:
    """Simple period returns of an equity series (daily bars in this version)."""
    return equity.pct_change().dropna()


def longest_drawdown_days(equity: pd.Series) -> int:
    """Longest peak-to-recovery span in calendar days (or peak to end if unrecovered)."""
    peak = equity.cummax()
    under = equity < peak
    longest, start = 0, None
    for ts, flag in under.items():
        if flag and start is None:
            start = prev
        elif not flag and start is not None:
            longest = max(longest, (ts - start).days)
            start = None
        prev = ts
    if start is not None:
        longest = max(longest, (equity.index[-1] - start).days)
    return longest


def return_metrics(equity: pd.Series, benchmark: pd.Series | None = None) -> dict:
    """Return and risk metrics for an equity curve, optionally vs a benchmark curve."""
    r = daily_returns(equity)
    with warnings.catch_warnings(), np.errstate(all="ignore"):
        warnings.simplefilter("ignore")
        out = {
            "total_return": _clean(equity.iloc[-1] / equity.iloc[0] - 1),
            "cagr": _clean(ep.annual_return(r)),
            "volatility_ann": _clean(ep.annual_volatility(r)),
            "sharpe": _clean(ep.sharpe_ratio(r)),
            "sortino": _clean(ep.sortino_ratio(r)),
            "max_drawdown": _clean(ep.max_drawdown(r)),
            "calmar": _clean(ep.calmar_ratio(r)),
            "max_drawdown_days": longest_drawdown_days(equity),
        }
        if benchmark is not None:
            b = daily_returns(benchmark).reindex(r.index).fillna(0.0)
            alpha, beta = ep.alpha_beta(r, b)
            out["alpha"], out["beta"] = _clean(alpha), _clean(beta)
    return out


def trade_metrics(trades: pd.DataFrame, engine_stats: dict, equity: pd.DataFrame) -> dict:
    """Trade statistics: engine-provided where available, simple arithmetic otherwise."""
    n = len(trades)
    wins = trades.loc[trades["net_pnl"] > 0, "net_pnl"].sum() if n else 0.0
    losses = trades.loc[trades["net_pnl"] < 0, "net_pnl"].sum() if n else 0.0
    return {
        "trades": n,
        "win_rate": _clean(engine_stats.get("Win Rate")) if n else None,
        "expectancy": _clean(engine_stats.get("Expectancy")) if n else None,
        "avg_win": _clean(engine_stats.get("Avg Winner")) if n else None,
        "avg_loss": _clean(engine_stats.get("Avg Loser")) if n else None,
        "profit_factor": _clean(wins / abs(losses)) if losses else None,
        "avg_trade_return": _clean(trades["return_pct"].mean()) if n else None,
        "avg_bars_held": _clean(trades["bars_held"].mean()) if n else None,
        "exposure": _clean((equity["position_qty"] != 0).mean()),
        "commission_total": _clean(trades["commission"].sum()) if n else 0.0,
        "final_equity": _clean(equity["equity"].iloc[-1]),
    }

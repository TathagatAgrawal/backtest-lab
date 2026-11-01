"""Run a compiled SignalPlan through vectorbt, as an independent check on the NautilusTrader backend.

vectorbt is a dev-only dependency (Apache-2.0 + Commons Clause permits internal
testing; it is never imported from ``src/`` or shipped). The mapping mirrors the
execution model in ``engine/nautilus_backend.py``:

* next_open: signals are shifted one bar and filled at that bar's open;
  on_close: filled at the signal bar's close.
* Entry/exit conflicts on one bar resolve to the exit (our ``want = entry & ~exit``).
* Stops and targets are anchored to the fill price; a gap fills at the open.
* Sizing is a percent of available cash in whole shares.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
import vectorbt as vbt

from backtest_lab.compiler.compile import SignalPlan
from backtest_lab.spec.models import RunConfig


@dataclass
class VbtResult:
    """Normalised vectorbt output for comparison."""

    trades: pd.DataFrame  # entry_idx, exit_idx, entry_price, exit_price, size, pnl, direction, status
    equity: pd.Series


def run_vectorbt(bars: pd.DataFrame, plan: SignalPlan, run: RunConfig, amounts: pd.Series | None = None) -> VbtResult:
    """Simulate the plan with vectorbt's ``Portfolio.from_signals``.

    ``amounts`` (shares, indexed like ``bars``) replaces percent sizing, so execution
    can be compared with identical position sizes.
    """
    bars = bars.loc[bars.index >= plan.first_tradable] if plan.first_tradable is not None else bars
    sig = plan.signals.loc[bars.index]
    next_open = run.fill_timing == "next_open"
    shift = (lambda s: s.shift(1, fill_value=False)) if next_open else (lambda s: s)
    entries, exits = shift(sig["long_entry"]), shift(sig["long_exit"])
    short_entries, short_exits = shift(sig["short_entry"]), shift(sig["short_exit"])
    # Our engine closes everything at the last bar's close and ignores signals that would execute after it.
    exits = exits.copy()
    exits.iloc[-1] = True
    entries = entries.copy()
    entries.iloc[-1] = False
    if plan.allow_short:
        short_exits = short_exits.copy()
        short_exits.iloc[-1] = True
        short_entries = short_entries.copy()
        short_entries.iloc[-1] = False
    price = bars["open"].copy() if next_open else bars["close"].copy()
    price.iloc[-1] = bars["close"].iloc[-1]  # end-of-test close happens at the close
    sl = plan.trailing_stop if plan.trailing_stop is not None else plan.stop_loss
    pf = vbt.Portfolio.from_signals(
        close=bars["close"],
        open=bars["open"],
        high=bars["high"],
        low=bars["low"],
        entries=entries,
        exits=exits,
        short_entries=short_entries if plan.allow_short else None,
        short_exits=short_exits if plan.allow_short else None,
        price=price,
        size=amounts.loc[bars.index].fillna(np.inf).to_numpy() if amounts is not None
        else plan.size_pct / (1 + (run.slippage_bps + run.spread_bps / 2) / 10_000 + run.commission_pct),
        size_type="amount" if amounts is not None else "percent",
        size_granularity=1,
        fees=run.commission_pct,
        slippage=(run.slippage_bps + run.spread_bps / 2) / 10_000,
        sl_stop=np.nan if sl is None else sl,
        sl_trail=plan.trailing_stop is not None,
        tp_stop=np.nan if plan.take_profit is None else plan.take_profit,
        stop_entry_price="fillprice",
        upon_long_conflict="exit",
        upon_short_conflict="exit",
        upon_opposite_entry="reverse",
        init_cash=run.initial_capital,
        freq="1D",
    )
    rec = pf.trades.records
    trades = pd.DataFrame(
        {
            "entry_idx": rec["entry_idx"],
            "exit_idx": rec["exit_idx"],
            "entry_price": rec["entry_price"],
            "exit_price": rec["exit_price"],
            "size": rec["size"],
            "pnl": rec["pnl"],
            "direction": np.where(rec["direction"] == 0, "long", "short"),
            "status": rec["status"],
        }
    )
    return VbtResult(trades=trades, equity=pf.value())

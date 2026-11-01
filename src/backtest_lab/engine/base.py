"""Engine-agnostic result types shared by all simulation backends."""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd


@dataclass
class EngineResult:
    """Normalised output of one simulation run.

    ``fills``: one row per fill (ts, side, quantity, price, commission, order_type, reason).
    ``trades``: one row per round trip (see TRADE_COLUMNS in backtest_lab.results).
    ``equity``: one row per bar (ts, equity, cash, position_qty, exposure).
    ``engine_stats``: the engine's own statistics, untouched.
    """

    fills: pd.DataFrame
    trades: pd.DataFrame
    equity: pd.DataFrame
    engine_stats: dict[str, float]
    engine: str
    engine_version: str
    warnings: list[dict] = field(default_factory=list)

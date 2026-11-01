"""Spec -> SignalPlan compilation (glue G1-G3 in docs/DESIGN.md §5.7).

Everything here is vectorized and causal by construction: indicators come from
TA-Lib, operands can only look backwards (``shift >= 0``), and comparisons
involving NaN (warm-up) evaluate to False. No fills, positions or PnL are
computed here; that is the engine's job.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from backtest_lab.catalog.indicators import INDICATORS
from backtest_lab.spec.models import (
    PRICE_FIELDS,
    AllNode,
    AlwaysNode,
    AnyNode,
    CompareNode,
    ConstOperand,
    IndOperand,
    NotNode,
    ParamOperand,
    ParamRef,
    PriceOperand,
    StrategySpec,
    TrendNode,
)
from backtest_lab.spec.validate import validate_spec, warmup_bars

SIGNAL_COLUMNS = ("long_entry", "long_exit", "short_entry", "short_exit")


@dataclass
class SignalPlan:
    """Compiled decisions per bar, plus resolved risk and sizing settings."""

    signals: pd.DataFrame  # boolean columns SIGNAL_COLUMNS, indexed like the bars
    indicators: dict[str, pd.Series]  # "id" or "id.output" -> series (for charts)
    params: dict[str, Any]
    stop_loss: float | None
    take_profit: float | None
    trailing_stop: float | None
    size_pct: float
    allow_short: bool
    warmup_bars: int
    first_tradable: pd.Timestamp | None = None
    meta: dict[str, Any] = field(default_factory=dict)


def price_series(bars: pd.DataFrame, name: str) -> np.ndarray:
    """Return a price field (including derived hl2/hlc3/ohlc4) as float64."""
    if name == "hl2":
        return ((bars["high"] + bars["low"]) / 2).to_numpy(dtype="float64")
    if name == "hlc3":
        return ((bars["high"] + bars["low"] + bars["close"]) / 3).to_numpy(dtype="float64")
    if name == "ohlc4":
        return ((bars["open"] + bars["high"] + bars["low"] + bars["close"]) / 4).to_numpy(dtype="float64")
    return bars[name].to_numpy(dtype="float64")


def _scalar(value: Any, params: dict[str, Any]) -> Any:
    """Resolve a literal-or-ParamRef slot to its concrete value."""
    return params[value.param] if isinstance(value, ParamRef) else value


def compute_indicators(spec: StrategySpec, params: dict[str, Any], bars: pd.DataFrame) -> dict[str, np.ndarray]:
    """Evaluate every indicator node in order; keys are ``id`` (single output) and ``id.output``."""
    out: dict[str, np.ndarray] = {}
    for node in spec.indicators:
        defn = INDICATORS[node.fn]
        args = {p.name: p.default for p in defn.params}
        args.update({k: _scalar(v, params) for k, v in node.params.items()})
        arrays: dict[str, np.ndarray] = {}
        for name in defn.inputs:
            if name == "source":
                src = node.inputs.get("source", defn.source_default)
                if src in PRICE_FIELDS:
                    arrays["source"] = price_series(bars, src)
                else:
                    ref, _, o = src.partition(".")
                    arrays["source"] = out[f"{ref}.{o or 'value'}"]
            else:
                arrays[name] = price_series(bars, name)
        result = defn.compute(arrays, args)
        for oname, values in result.items():
            out[f"{node.id}.{oname}"] = np.asarray(values, dtype="float64")
        if len(defn.outputs) == 1:
            out[node.id] = out[f"{node.id}.{defn.outputs[0]}"]
    return out


def _lag(x: np.ndarray, k: int) -> np.ndarray:
    """Shift an array k bars into the past (k >= 0), padding with NaN."""
    if k == 0:
        return x
    y = np.full_like(x, np.nan, dtype="float64")
    y[k:] = x[:-k]
    return y


def _operand(op: Any, ind: dict[str, np.ndarray], bars: pd.DataFrame, params: dict[str, Any], n: int) -> np.ndarray:
    """Evaluate an operand to a float array of length n."""
    if isinstance(op, IndOperand):
        key = f"{op.ind}.{op.output}" if op.output else op.ind
        return _lag(ind[key], op.shift)
    if isinstance(op, PriceOperand):
        return _lag(price_series(bars, op.price), op.shift)
    if isinstance(op, ConstOperand):
        return np.full(n, float(op.const))
    if isinstance(op, ParamOperand):
        return np.full(n, float(params[op.param]))
    raise TypeError(f"unknown operand {op!r}")


def _cmp(a: np.ndarray, b: np.ndarray, fn) -> np.ndarray:
    """Apply a comparison where any NaN input yields False."""
    with np.errstate(invalid="ignore"):
        res = fn(a, b)
    return res & ~(np.isnan(a) | np.isnan(b))


def evaluate(node: Any, ind: dict[str, np.ndarray], bars: pd.DataFrame, params: dict[str, Any]) -> np.ndarray:
    """Recursively evaluate a condition tree to a boolean array."""
    n = len(bars)
    if isinstance(node, AllNode):
        acc = np.ones(n, dtype=bool)
        for child in node.all:
            acc &= evaluate(child, ind, bars, params)
        return acc
    if isinstance(node, AnyNode):
        acc = np.zeros(n, dtype=bool)
        for child in node.any:
            acc |= evaluate(child, ind, bars, params)
        return acc
    if isinstance(node, NotNode):
        return ~evaluate(node.not_, ind, bars, params)
    if isinstance(node, AlwaysNode):
        return np.ones(n, dtype=bool)
    if isinstance(node, TrendNode):
        v = _operand(node.value, ind, bars, params, n)
        k = int(_scalar(node.bars, params))
        return _cmp(v, _lag(v, k), np.greater if node.op == "rising" else np.less)
    if isinstance(node, CompareNode):
        a = _operand(node.left, ind, bars, params, n)
        b = _operand(node.right, ind, bars, params, n)
        if node.op in ("crosses_above", "crosses_below"):
            pa, pb = _lag(a, 1), _lag(b, 1)
            if node.op == "crosses_above":
                return _cmp(a, b, np.greater) & _cmp(pa, pb, np.less_equal)
            return _cmp(a, b, np.less) & _cmp(pa, pb, np.greater_equal)
        fn = {"gt": np.greater, "gte": np.greater_equal, "lt": np.less, "lte": np.less_equal}[node.op]
        return _cmp(a, b, fn)
    raise TypeError(f"unknown condition {node!r}")


def compile_plan(
    spec: StrategySpec | dict,
    params: dict[str, Any] | None,
    bars: pd.DataFrame,
    trade_start: pd.Timestamp | None = None,
) -> SignalPlan:
    """Compile a spec against bars into a SignalPlan.

    ``bars`` must include warm-up history before ``trade_start``; signals before
    ``trade_start`` are forced to False so the warm-up never trades.
    """
    spec, values = validate_spec(spec, params)
    ind = compute_indicators(spec, values, bars)
    cols = {}
    for name in SIGNAL_COLUMNS:
        node = getattr(spec.rules, name)
        cols[name] = evaluate(node, ind, bars, values) if node is not None else np.zeros(len(bars), dtype=bool)
    signals = pd.DataFrame(cols, index=bars.index)
    if trade_start is not None:
        signals.loc[signals.index < trade_start, :] = False
    if not spec.risk.allow_short:
        signals["short_entry"] = False
        signals["short_exit"] = False

    def level(lv: Any) -> float | None:
        """Resolve an optional percent level."""
        return None if lv is None else float(_scalar(lv.value, values))

    tradable = signals.index if trade_start is None else signals.index[signals.index >= trade_start]
    first = tradable[0] if len(tradable) else None
    return SignalPlan(
        signals=signals,
        indicators={k: pd.Series(v, index=bars.index) for k, v in ind.items()},
        params=values,
        stop_loss=level(spec.risk.stop_loss),
        take_profit=level(spec.risk.take_profit),
        trailing_stop=level(spec.risk.trailing_stop),
        size_pct=float(_scalar(spec.sizing.value, values)),
        allow_short=spec.risk.allow_short,
        warmup_bars=warmup_bars(spec, values),
        first_tradable=first,
    )

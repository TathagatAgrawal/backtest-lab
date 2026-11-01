"""Indicator catalog backed by TA-Lib (BSD).

Every entry declares its inputs, parameters (with ranges), outputs and warm-up so
the same definition drives the GUI pickers, API validation and the compiler. All
functions are causal: an output at bar t depends only on inputs at bars <= t,
which tests/test_causality.py verifies for every entry.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace

import numpy as np
import talib

Arrays = dict[str, np.ndarray]


@dataclass(frozen=True)
class ParamSpec:
    """One indicator argument with its type, default and valid range."""

    name: str
    type: str  # "int" | "float" | "choice"
    default: float | int | str
    min: float | None = None
    max: float | None = None
    choices: tuple[str, ...] | None = None
    description: str = ""


@dataclass(frozen=True)
class IndicatorDef:
    """A catalog indicator: metadata plus the function that computes it."""

    fn: str
    title: str
    category: str
    description: str
    inputs: tuple[str, ...]  # "source" (user-selectable series) or fixed fields: high, low, close, volume
    params: tuple[ParamSpec, ...]
    outputs: tuple[str, ...]
    warmup: Callable[[dict], int]
    compute: Callable[[Arrays, dict], Arrays]
    backend: str
    source_default: str = "close"
    overlay: bool = False  # drawn on the price pane (True) or in a separate pane (False)
    extra: dict = field(default_factory=dict)


def _length(default: int = 14, lo: int = 2, hi: int = 1000) -> ParamSpec:
    """Build the common ``length`` parameter."""
    return ParamSpec("length", "int", default, lo, hi, description="Lookback period in bars.")


def _ma(name: str, func: Callable, title: str, desc: str, default: int = 20) -> IndicatorDef:
    """Build a single-input moving-average style indicator."""
    return IndicatorDef(
        fn=name,
        title=title,
        category="trend",
        description=desc,
        inputs=("source",),
        params=(_length(default),),
        outputs=("value",),
        warmup=lambda p: int(p["length"]) - 1,
        compute=lambda a, p: {"value": func(a["source"], timeperiod=int(p["length"]))},
        backend=f"talib.{func.__name__}",
        overlay=True,
    )


def _single(
    name: str, func: Callable, title: str, category: str, desc: str, default: int = 14, overlay: bool = False
) -> IndicatorDef:
    """Build a single-input oscillator with a ``length`` parameter."""
    return IndicatorDef(
        fn=name,
        title=title,
        category=category,
        description=desc,
        inputs=("source",),
        params=(_length(default),),
        outputs=("value",),
        warmup=lambda p: int(p["length"]),
        compute=lambda a, p: {"value": func(a["source"], timeperiod=int(p["length"]))},
        backend=f"talib.{func.__name__}",
        overlay=overlay,
    )


def _hlc(name: str, func: Callable, title: str, category: str, desc: str, default: int = 14) -> IndicatorDef:
    """Build a high/low/close indicator with a ``length`` parameter."""
    return IndicatorDef(
        fn=name,
        title=title,
        category=category,
        description=desc,
        inputs=("high", "low", "close"),
        params=(_length(default),),
        outputs=("value",),
        warmup=lambda p: 2 * int(p["length"]),
        compute=lambda a, p: {"value": func(a["high"], a["low"], a["close"], timeperiod=int(p["length"]))},
        backend=f"talib.{func.__name__}",
    )


def _macd(a: Arrays, p: dict) -> Arrays:
    """Compute MACD line, signal line and histogram."""
    m, s, h = talib.MACD(a["source"], int(p["fast"]), int(p["slow"]), int(p["signal"]))
    return {"macd": m, "signal": s, "hist": h}


def _bbands(a: Arrays, p: dict) -> Arrays:
    """Compute Bollinger Bands."""
    up, mid, lo = talib.BBANDS(a["source"], int(p["length"]), float(p["std_up"]), float(p["std_dn"]), 0)
    return {"upper": up, "middle": mid, "lower": lo}


def _stoch(a: Arrays, p: dict) -> Arrays:
    """Compute the slow stochastic oscillator."""
    k, d = talib.STOCH(a["high"], a["low"], a["close"], int(p["k"]), int(p["smooth"]), 0, int(p["d"]), 0)
    return {"k": k, "d": d}


def _aroon(a: Arrays, p: dict) -> Arrays:
    """Compute Aroon up and down."""
    down, up = talib.AROON(a["high"], a["low"], int(p["length"]))
    return {"up": up, "down": down}


_LIST: list[IndicatorDef] = [
    _ma("SMA", talib.SMA, "Simple Moving Average", "Arithmetic mean of the last N values."),
    _ma("EMA", talib.EMA, "Exponential Moving Average", "Moving average weighting recent values more."),
    _ma("WMA", talib.WMA, "Weighted Moving Average", "Linearly weighted moving average."),
    _ma("DEMA", talib.DEMA, "Double EMA", "Double exponential moving average (less lag)."),
    _ma("TEMA", talib.TEMA, "Triple EMA", "Triple exponential moving average (even less lag)."),
    _ma("KAMA", talib.KAMA, "Kaufman Adaptive MA", "Moving average that adapts to volatility.", 30),
    IndicatorDef(
        fn="MACD",
        title="MACD",
        category="trend",
        description="Moving Average Convergence/Divergence: fast EMA minus slow EMA, with a signal line.",
        inputs=("source",),
        params=(
            ParamSpec("fast", "int", 12, 2, 500, description="Fast EMA period."),
            ParamSpec("slow", "int", 26, 2, 1000, description="Slow EMA period."),
            ParamSpec("signal", "int", 9, 1, 500, description="Signal EMA period."),
        ),
        outputs=("macd", "signal", "hist"),
        warmup=lambda p: int(p["slow"]) + int(p["signal"]) - 2,
        compute=_macd,
        backend="talib.MACD",
    ),
    IndicatorDef(
        fn="ADX",
        title="Average Directional Index",
        category="trend",
        description="Trend strength (0-100), regardless of direction.",
        inputs=("high", "low", "close"),
        params=(_length(14),),
        outputs=("value",),
        warmup=lambda p: 2 * int(p["length"]),
        compute=lambda a, p: {"value": talib.ADX(a["high"], a["low"], a["close"], int(p["length"]))},
        backend="talib.ADX",
    ),
    IndicatorDef(
        fn="AROON",
        title="Aroon",
        category="trend",
        description="Bars since the highest high / lowest low, scaled 0-100.",
        inputs=("high", "low"),
        params=(_length(25),),
        outputs=("up", "down"),
        warmup=lambda p: int(p["length"]),
        compute=_aroon,
        backend="talib.AROON",
    ),
    IndicatorDef(
        fn="SAR",
        title="Parabolic SAR",
        category="trend",
        description="Stop-and-reverse trailing level.",
        inputs=("high", "low"),
        params=(
            ParamSpec("acceleration", "float", 0.02, 0.001, 1.0, description="Acceleration step."),
            ParamSpec("maximum", "float", 0.2, 0.01, 1.0, description="Maximum acceleration."),
        ),
        outputs=("value",),
        warmup=lambda p: 1,
        compute=lambda a, p: {
            "value": talib.SAR(a["high"], a["low"], float(p["acceleration"]), float(p["maximum"]))
        },
        backend="talib.SAR",
        overlay=True,
    ),
    _single("RSI", talib.RSI, "Relative Strength Index", "momentum", "Momentum oscillator (0-100)."),
    _single("ROC", talib.ROC, "Rate of Change", "momentum", "Percent change over N bars.", 10),
    _single("MOM", talib.MOM, "Momentum", "momentum", "Difference from N bars ago.", 10),
    _hlc("CCI", talib.CCI, "Commodity Channel Index", "momentum", "Deviation from the typical-price mean.", 20),
    _hlc("WILLR", talib.WILLR, "Williams %R", "momentum", "Close relative to the N-bar range (-100..0)."),
    IndicatorDef(
        fn="STOCH",
        title="Stochastic Oscillator",
        category="momentum",
        description="Close relative to the N-bar range, smoothed (0-100).",
        inputs=("high", "low", "close"),
        params=(
            ParamSpec("k", "int", 14, 1, 500, description="%K lookback."),
            ParamSpec("smooth", "int", 3, 1, 100, description="%K smoothing."),
            ParamSpec("d", "int", 3, 1, 100, description="%D smoothing."),
        ),
        outputs=("k", "d"),
        warmup=lambda p: int(p["k"]) + int(p["smooth"]) + int(p["d"]),
        compute=_stoch,
        backend="talib.STOCH",
    ),
    IndicatorDef(
        fn="MFI",
        title="Money Flow Index",
        category="volume",
        description="Volume-weighted RSI (0-100).",
        inputs=("high", "low", "close", "volume"),
        params=(_length(14),),
        outputs=("value",),
        warmup=lambda p: int(p["length"]),
        compute=lambda a, p: {
            "value": talib.MFI(a["high"], a["low"], a["close"], a["volume"], int(p["length"]))
        },
        backend="talib.MFI",
    ),
    _hlc("ATR", talib.ATR, "Average True Range", "volatility", "Average of the true range (price units)."),
    _hlc("NATR", talib.NATR, "Normalized ATR", "volatility", "ATR as a percent of close."),
    IndicatorDef(
        fn="BBANDS",
        title="Bollinger Bands",
        category="volatility",
        description="Moving average with bands k standard deviations above and below.",
        inputs=("source",),
        params=(
            _length(20),
            ParamSpec("std_up", "float", 2.0, 0.1, 10, description="Upper band width in std devs."),
            ParamSpec("std_dn", "float", 2.0, 0.1, 10, description="Lower band width in std devs."),
        ),
        outputs=("upper", "middle", "lower"),
        warmup=lambda p: int(p["length"]) - 1,
        compute=_bbands,
        backend="talib.BBANDS",
        overlay=True,
    ),
    _single("STDDEV", talib.STDDEV, "Standard Deviation", "volatility", "Rolling standard deviation.", 20),
    _single(
        "HIGHEST", talib.MAX, "Highest", "price", "Highest value over N bars (Donchian upper).", 20, overlay=True
    ),
    _single("LOWEST", talib.MIN, "Lowest", "price", "Lowest value over N bars (Donchian lower).", 20, overlay=True),
    IndicatorDef(
        fn="OBV",
        title="On-Balance Volume",
        category="volume",
        description="Cumulative volume signed by the close-to-close direction.",
        inputs=("source", "volume"),
        params=(),
        outputs=("value",),
        warmup=lambda p: 1,
        compute=lambda a, p: {"value": talib.OBV(a["source"], a["volume"])},
        backend="talib.OBV",
    ),
    IndicatorDef(
        fn="AD",
        title="Accumulation/Distribution",
        category="volume",
        description="Chaikin accumulation/distribution line.",
        inputs=("high", "low", "close", "volume"),
        params=(),
        outputs=("value",),
        warmup=lambda p: 1,
        compute=lambda a, p: {"value": talib.AD(a["high"], a["low"], a["close"], a["volume"])},
        backend="talib.AD",
    ),
]

# HIGHEST/LOWEST conventionally read high/low rather than close.
_SOURCE_OVERRIDES = {"HIGHEST": "high", "LOWEST": "low"}
_LIST = [replace(d, source_default=_SOURCE_OVERRIDES.get(d.fn, d.source_default)) for d in _LIST]

INDICATORS: dict[str, IndicatorDef] = {d.fn: d for d in _LIST}


def default_params(defn: IndicatorDef) -> dict:
    """Return the catalog default for every parameter of an indicator."""
    return {p.name: p.default for p in defn.params}


def catalog_json() -> list[dict]:
    """Serialise the catalog for ``GET /api/v1/catalog/indicators``."""
    out = []
    for d in INDICATORS.values():
        out.append(
            {
                "fn": d.fn,
                "title": d.title,
                "category": d.category,
                "description": d.description,
                "inputs": list(d.inputs),
                "source_default": d.source_default if "source" in d.inputs else None,
                "params": [
                    {
                        "name": p.name,
                        "type": p.type,
                        "default": p.default,
                        "min": p.min,
                        "max": p.max,
                        "description": p.description,
                    }
                    for p in d.params
                ],
                "outputs": list(d.outputs),
                "overlay": d.overlay,
                "backend": d.backend,
            }
        )
    return out

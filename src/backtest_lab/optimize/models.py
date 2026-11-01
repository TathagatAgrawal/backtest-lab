"""Optimization definition (validated) and search-space construction from a strategy's parameters."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from backtest_lab.spec.models import StrategySpec

# Objective keys -> label. All are maximised (max_drawdown is negative, so maximising it minimises the drawdown).
OBJECTIVES: dict[str, str] = {
    "sharpe": "Sharpe ratio",
    "sortino": "Sortino ratio",
    "calmar": "Calmar ratio",
    "cagr": "CAGR",
    "total_return": "Total return",
    "profit_factor": "Profit factor",
    "max_drawdown": "Max drawdown (smallest)",
}
CONSTRAINT_METRICS = ["max_drawdown", "trades", "win_rate", "exposure", "sharpe", "cagr", "profit_factor",
                      "volatility_ann"]
MAX_GRID = 5000
FLOAT_GRID_POINTS = 10


class _Strict(BaseModel):
    """Reject unknown fields."""

    model_config = ConfigDict(extra="forbid")


class ParamRange(_Strict):
    """Per-parameter search range; omitted bounds fall back to the strategy's parameter definition."""

    include: bool = True
    min: float | None = None
    max: float | None = None
    step: float | None = None


class Constraint(_Strict):
    """A hard filter on in-sample metrics, e.g. ``max_drawdown >= -0.25`` or ``trades >= 10``."""

    metric: Literal["max_drawdown", "trades", "win_rate", "exposure", "sharpe", "cagr", "profit_factor",
                    "volatility_ann"]
    op: Literal[">=", "<="]
    value: float


class Validation(_Strict):
    """How results are validated out of sample."""

    mode: Literal["none", "holdout", "walk_forward"] = "holdout"
    train_fraction: float = Field(default=0.7, ge=0.3, le=0.9)  # holdout
    folds: int = Field(default=4, ge=2, le=10)  # walk-forward
    oos_fraction: float = Field(default=0.4, ge=0.1, le=0.7)  # walk-forward: share of the period tested OOS
    anchored: bool = True  # walk-forward: expanding (True) or rolling (False) training window


class OptimizationConfig(_Strict):
    """Everything that defines an optimization besides the strategy and the RunConfig."""

    method: Literal["grid", "random", "tpe"] = "tpe"
    n_trials: int = Field(default=100, ge=1, le=MAX_GRID)
    seed: int = 42
    objective: Literal["sharpe", "sortino", "calmar", "cagr", "total_return", "profit_factor", "max_drawdown"] = "sharpe"
    constraints: list[Constraint] = Field(default_factory=list)
    space: dict[str, ParamRange] = Field(default_factory=dict)
    validation: Validation = Field(default_factory=Validation)
    top_k: int = Field(default=5, ge=0, le=20)  # neighbourhood-stability checks for the best K


@dataclass(frozen=True)
class Dim:
    """One searchable dimension."""

    name: str
    kind: Literal["int", "float", "choice"]
    low: float | None = None
    high: float | None = None
    step: float | None = None
    choices: tuple | None = None

    def grid(self) -> list:
        """Values used by grid search."""
        if self.kind == "choice":
            return list(self.choices or ())
        if self.kind == "int":
            step = int(self.step or 1)
            return list(range(int(self.low), int(self.high) + 1, step))
        if self.step:
            n = int(math.floor((self.high - self.low) / self.step + 1e-9)) + 1
            return [round(self.low + i * self.step, 10) for i in range(n)]
        return [float(v) for v in np.linspace(self.low, self.high, FLOAT_GRID_POINTS)]

    def neighbours(self, value) -> list:
        """Adjacent values (one step either side, within range) for stability checks."""
        if self.kind == "choice":
            return []
        step = self.step or (self.high - self.low) / (FLOAT_GRID_POINTS - 1)
        out = []
        for v in (value - step, value + step):
            if self.low - 1e-12 <= v <= self.high + 1e-12:
                out.append(int(round(v)) if self.kind == "int" else round(float(v), 10))
        return out


class SpaceError(ValueError):
    """The requested search space is invalid (message is user-facing)."""


def search_space(spec: StrategySpec, cfg: OptimizationConfig) -> list[Dim]:
    """Build dimensions from the strategy's parameters, applying ``cfg.space`` overrides."""
    unknown = set(cfg.space) - set(spec.parameters)
    if unknown:
        raise SpaceError(f"Unknown parameters in search space: {sorted(unknown)}. Declared: {sorted(spec.parameters)}.")
    dims: list[Dim] = []
    for name, p in spec.parameters.items():
        r = cfg.space.get(name, ParamRange(include=p.optimize))
        if not r.include:
            continue
        if p.type == "bool":
            dims.append(Dim(name, "choice", choices=(False, True)))
        elif p.type == "choice":
            dims.append(Dim(name, "choice", choices=tuple(p.choices or ())))
        else:
            low = r.min if r.min is not None else p.min
            high = r.max if r.max is not None else p.max
            step = r.step if r.step is not None else p.step
            if low is None or high is None or low > high:
                raise SpaceError(f"Parameter '{name}' needs a valid range (min <= max).")
            if p.min is not None and p.max is not None and (low < p.min or high > p.max):
                raise SpaceError(f"Range for '{name}' must stay within its declared bounds [{p.min:g}, {p.max:g}].")
            if p.type == "int":
                dims.append(Dim(name, "int", float(int(low)), float(int(high)), max(1.0, float(int(step or 1)))))
            else:
                dims.append(Dim(name, "float", float(low), float(high), float(step) if step else None))
    if not dims:
        raise SpaceError("No parameters to optimize. Include at least one parameter in the search space.")
    return dims


def grid_size(dims: list[Dim]) -> int:
    """Number of combinations in a full grid."""
    return int(np.prod([len(d.grid()) for d in dims], dtype=float))

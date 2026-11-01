"""Simulation backends behind a swappable interface; NautilusTrader is the primary engine."""

from backtest_lab.engine.base import EngineResult
from backtest_lab.engine.nautilus_backend import run_nautilus

__all__ = ["EngineResult", "run_nautilus"]

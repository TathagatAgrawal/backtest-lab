"""Deflated Sharpe Ratio against the worked example in Bailey & López de Prado (2014)."""

import math

import numpy as np
import pytest

from backtest_lab.optimize.dsr import deflated_sharpe, deflated_sharpe_from_trials, expected_max_sharpe


def test_paper_example():
    """Annualised SR 2.5, T=1250 daily, N=100, V[SR]=1/2 annualised, skew -3, kurtosis 10 -> DSR 0.9004."""
    periods = 250
    sr = 2.5 / math.sqrt(periods)
    var = 0.5 / periods
    assert expected_max_sharpe(var, 100) * math.sqrt(periods) == pytest.approx(1.7893, abs=1e-3)
    assert deflated_sharpe(sr, var, 100, 1250, skew=-3, kurtosis=10) == pytest.approx(0.9004, abs=5e-4)


def test_more_trials_deflate_more():
    """The same best Sharpe is less convincing after more trials."""
    a = deflated_sharpe(0.08, 0.001, 10, 1000)
    b = deflated_sharpe(0.08, 0.001, 1000, 1000)
    assert a > b


def test_from_trials_matches_direct():
    """The annualised helper converts to per-period units consistently."""
    rng = np.random.default_rng(0)
    trials = list(rng.normal(0.5, 0.3, 50))
    best = max(trials)
    direct = deflated_sharpe(best / math.sqrt(252), float(np.var(np.array(trials) / math.sqrt(252), ddof=1)), 50, 2000)
    assert deflated_sharpe_from_trials(best, trials, 2000, 0.0, 3.0) == pytest.approx(direct)
    assert deflated_sharpe_from_trials(1.0, [1.0], 2000, 0.0, 3.0) is None

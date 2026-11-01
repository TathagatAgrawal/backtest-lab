"""Deflated Sharpe Ratio (Bailey & López de Prado, 2014). Custom metric, isolated and tested.

Answers: given that N parameter sets were tried, how likely is the best Sharpe
ratio to be genuinely positive rather than the luck of selection? Uses
non-annualised (per-period) Sharpe ratios throughout.

    SR0 = sqrt(V[SR_n]) * ((1 - g) * Z^-1(1 - 1/N) + g * Z^-1(1 - 1/(N e)))
    DSR = Z( (SR - SR0) * sqrt(T - 1) / sqrt(1 - skew * SR + (kurt - 1) / 4 * SR^2) )

where g is the Euler-Mascheroni constant, Z the standard normal CDF, T the number of
returns, and kurt the (non-excess) kurtosis of the selected strategy's returns.
"""

from __future__ import annotations

import math

import numpy as np
from scipy.stats import norm

EULER_GAMMA = 0.5772156649015329


def expected_max_sharpe(sr_variance: float, n_trials: int) -> float:
    """Expected maximum per-period Sharpe among ``n_trials`` skill-less trials (SR0)."""
    if n_trials < 2 or sr_variance <= 0:
        return 0.0
    g = EULER_GAMMA
    return math.sqrt(sr_variance) * ((1 - g) * norm.ppf(1 - 1 / n_trials) + g * norm.ppf(1 - 1 / (n_trials * math.e)))


def deflated_sharpe(sr: float, sr_variance: float, n_trials: int, n_obs: int, skew: float = 0.0,
                    kurtosis: float = 3.0) -> float | None:
    """Probability that the true per-period Sharpe exceeds SR0, the best expected by chance."""
    if n_obs < 3 or not all(map(math.isfinite, (sr, sr_variance, skew, kurtosis))):
        return None
    sr0 = expected_max_sharpe(sr_variance, n_trials)
    denom = 1 - skew * sr + (kurtosis - 1) / 4 * sr**2
    if denom <= 0:
        return None
    return float(norm.cdf((sr - sr0) * math.sqrt(n_obs - 1) / math.sqrt(denom)))


def deflated_sharpe_from_trials(best_sharpe_ann: float, trial_sharpes_ann: list[float], n_obs: int,
                                skew: float | None, kurtosis: float | None, periods_per_year: int = 252) -> float | None:
    """DSR from annualised Sharpe ratios of the selected strategy and of all valid trials."""
    vals = np.array([s for s in trial_sharpes_ann if s is not None and math.isfinite(s)], dtype=float)
    if len(vals) < 2 or best_sharpe_ann is None or not math.isfinite(best_sharpe_ann):
        return None
    scale = math.sqrt(periods_per_year)
    return deflated_sharpe(best_sharpe_ann / scale, float(np.var(vals / scale, ddof=1)), len(vals), n_obs,
                           skew if skew is not None else 0.0, kurtosis if kurtosis is not None else 3.0)

"""Cross-validate the NautilusTrader backend against vectorbt for every preset (docs/DESIGN.md §12.4).

Two independent engines must agree on which bars trade, at what prices, and on the
resulting equity. Known, documented differences are listed in KNOWN_DIFFERENCES.md.
"""

import numpy as np
import pandas as pd
import pytest

from backtest_lab.compiler.compile import compile_plan
from backtest_lab.engine.nautilus_backend import run_nautilus
from backtest_lab.presets import ORDER, load_preset
from backtest_lab.spec.models import RunConfig
from tests.conftest import random_walk
from tests.crossval.vbt_backend import run_vectorbt

DATASETS = {"rw21": random_walk(2500, seed=21), "rw34": random_walk(2500, seed=34)}
CONFIGS = {
    "close_nocost": dict(fill_timing="on_close", slippage_bps=0, commission_pct=0),
    "open_nocost": dict(fill_timing="next_open", slippage_bps=0, commission_pct=0),
    "open_costs": dict(fill_timing="next_open", slippage_bps=5, spread_bps=4, commission_pct=0.0005),
}
TICK = 1e-4


def _both(preset_id: str, data: str, cfg: str, matched_sizes: bool):
    """Run a preset through both engines; optionally give vectorbt NautilusTrader's share quantities."""
    bars = DATASETS[data]
    spec = load_preset(preset_id)["spec"]
    plan = compile_plan(spec, None, bars, trade_start=bars.index[0])
    run = RunConfig(symbol="TEST", **CONFIGS[cfg])
    nt = run_nautilus("TEST", bars, plan, run)
    amounts = None
    if matched_sizes:
        amounts = pd.Series(np.nan, index=bars.index)
        entry_idx = bars.index.searchsorted(nt.trades["entry_time"])
        amounts.iloc[entry_idx] = nt.trades["quantity"].to_numpy()
    vb = run_vectorbt(bars, plan, run, amounts)
    return bars, nt, vb


def _kd5(bars, nt, vb) -> np.ndarray:
    """Trades explained by KD5: we exit by signal at the bar's open; vectorbt prefers a later intrabar stop.

    Only allowed when our exit is a signal filled at that bar's open (within the slippage), and vectorbt's
    exit price is a stop level strictly inside the same bar's range.
    """
    exit_idx = bars.index.searchsorted(nt.trades["exit_time"])
    bar_open = bars["open"].to_numpy()[exit_idx]
    lo, hi = bars["low"].to_numpy()[exit_idx], bars["high"].to_numpy()[exit_idx]
    ours_at_open = (nt.trades["exit_reason"].to_numpy() == "signal") & (np.abs(nt.trades["exit_price"] / bar_open - 1) < 5e-3)
    theirs = vb.trades["exit_price"].to_numpy()
    differs = np.abs(nt.trades["exit_price"].to_numpy() - theirs) > TICK
    return differs & ours_at_open & (theirs >= lo - TICK) & (theirs <= hi + TICK)


def _assert_same_trades(bars, nt, vb) -> np.ndarray:
    """Same trades: count, direction, entry/exit bars and prices (to the tick). Returns the KD5 mask."""
    assert len(nt.trades) == len(vb.trades), "trade count differs"
    np.testing.assert_array_equal(bars.index.searchsorted(nt.trades["entry_time"]), vb.trades["entry_idx"])
    np.testing.assert_array_equal(bars.index.searchsorted(nt.trades["exit_time"]), vb.trades["exit_idx"])
    np.testing.assert_array_equal(nt.trades["direction"].to_numpy(), vb.trades["direction"].to_numpy())
    np.testing.assert_allclose(nt.trades["entry_price"], vb.trades["entry_price"], atol=TICK)
    kd5 = _kd5(bars, nt, vb)
    np.testing.assert_allclose(nt.trades["exit_price"][~kd5], vb.trades["exit_price"][~kd5], atol=TICK)
    return kd5


@pytest.mark.parametrize("cfg", sorted(CONFIGS))
@pytest.mark.parametrize("data", sorted(DATASETS))
@pytest.mark.parametrize("preset_id", ORDER)
def test_execution_matches_with_identical_sizes(preset_id, data, cfg):
    """Given the same share quantities, both engines produce the same trades and equity curve."""
    bars, nt, vb = _both(preset_id, data, cfg, matched_sizes=True)
    kd5 = _assert_same_trades(bars, nt, vb)
    np.testing.assert_allclose(nt.trades["quantity"], vb.trades["size"])
    if not kd5.any():
        rel = ((nt.equity["equity"] - vb.equity).abs() / vb.equity).max()
        assert rel < 2e-5, f"equity curves differ by up to {rel:.2e} (relative)"
        return
    # Up to the first KD5 exit the curves must match; afterwards the gap must be explained by KD5 exits alone.
    first = bars.index.searchsorted(nt.trades["exit_time"][kd5].iloc[0])
    rel = ((nt.equity["equity"] - vb.equity).abs() / vb.equity).iloc[:first].max()
    assert rel < 2e-5, f"equity curves differ by up to {rel:.2e} before the first KD5 exit"
    sign = np.where(nt.trades["direction"] == "long", 1.0, -1.0)
    explained = ((nt.trades["exit_price"] - vb.trades["exit_price"]) * nt.trades["quantity"] * sign)[kd5].sum()
    gap = nt.equity["equity"].iloc[-1] - vb.equity.iloc[-1]
    assert gap == pytest.approx(explained, rel=0.02, abs=1.0), f"final gap {gap:.2f} not explained by KD5 ({explained:.2f})"


@pytest.mark.parametrize("cfg", sorted(CONFIGS))
@pytest.mark.parametrize("preset_id", ORDER)
def test_independent_sizing_agrees(preset_id, cfg):
    """With each engine sizing on its own, trades still match and sizes differ only by rounding."""
    bars, nt, vb = _both(preset_id, "rw21", cfg, matched_sizes=False)
    _assert_same_trades(bars, nt, vb)
    rel_qty = ((nt.trades["quantity"] - vb.trades["size"]).abs() / vb.trades["size"]).max()
    # Sizing differences compound along the equity path, so later trades drift slightly further apart.
    assert rel_qty <= 1e-2, f"share counts differ by {rel_qty:.2%}, more than sizing-formula drift"
    final_rel = abs(nt.equity["equity"].iloc[-1] / vb.equity.iloc[-1] - 1)
    assert final_rel < 1e-2, f"final equity differs by {final_rel:.3%}"

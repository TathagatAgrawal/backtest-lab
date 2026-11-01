"""Engine integration tests with hand-computed expectations (docs/DESIGN.md §5.10).

Bar fill rules under test are NautilusTrader's documented behaviour: a stop that
the bar moves through intrabar fills at the trigger price; a stop the bar opens
beyond fills at the open (gap). Market orders decided on a bar fill at its close.
"""

import pandas as pd
import pytest

from backtest_lab.compiler.compile import compile_plan
from backtest_lab.engine.nautilus_backend import run_nautilus
from backtest_lab.presets import ORDER, load_preset
from tests.conftest import make_bars, random_walk


def _spec(rules: dict, risk: dict | None = None, size: float = 0.5) -> dict:
    """Minimal spec with the given rules and risk block."""
    return {"metadata": {"name": "t"}, "rules": rules, "risk": risk or {}, "sizing": {"value": size}}


def _run(spec: dict, bars: pd.DataFrame, capital: float = 100_000, commission: float = 0.0):
    """Compile and run with trading from the first bar."""
    plan = compile_plan(spec, None, bars, trade_start=bars.index[0])
    return run_nautilus("TEST", bars, plan, capital, commission)


ENTER_FIRST = {"long_entry": {"op": "always"}}


def test_market_entry_fills_at_signal_bar_close():
    """Entry decided on bar 0 fills at bar 0's close, sized as whole shares of 50% equity."""
    bars = make_bars([100, 101, 102, 103])
    res = _run(_spec(ENTER_FIRST), bars)
    first = res.fills.iloc[0]
    assert first["ts"] == bars.index[0] and first["price"] == 100 and first["quantity"] == 500
    assert res.trades.iloc[0]["exit_reason"] == "end_of_test"
    assert res.trades.iloc[0]["exit_price"] == 103


def test_stop_loss_intrabar_fills_at_trigger():
    """A 5% stop hit intrabar fills at 95."""
    bars = make_bars([100, 98, 96, 97], opens=[100, 100, 97, 96], highs=[100, 101, 97.5, 97.5],
                     lows=[100, 96, 94, 95.5])
    res = _run(_spec(ENTER_FIRST, {"stop_loss": {"value": 0.05}}), bars)
    t = res.trades.iloc[0]
    assert t["exit_reason"] == "stop_loss" and t["exit_price"] == pytest.approx(95.0)
    assert t["exit_time"] == bars.index[2]


def test_stop_loss_gap_fills_at_open():
    """A stop the bar gaps through fills at the open, not the trigger."""
    bars = make_bars([100, 98, 91, 92], opens=[100, 100, 90, 91], highs=[100, 101, 92, 93],
                     lows=[100, 96, 89, 90])
    res = _run(_spec(ENTER_FIRST, {"stop_loss": {"value": 0.05}}), bars)
    t = res.trades.iloc[0]
    assert t["exit_reason"] == "stop_loss" and t["exit_price"] == pytest.approx(90.0)


def test_take_profit_fills_at_limit():
    """A 10% target fills at 110 when the high reaches it."""
    bars = make_bars([100, 105, 108, 107], opens=[100, 101, 106, 108], highs=[100, 106, 112, 109],
                     lows=[100, 100, 105, 106])
    res = _run(_spec(ENTER_FIRST, {"take_profit": {"value": 0.10}}), bars)
    t = res.trades.iloc[0]
    assert t["exit_reason"] == "take_profit" and t["exit_price"] == pytest.approx(110.0)


def test_trailing_stop_ratchets_up():
    """A 10% trailing stop follows the 120 high to 108 and fills there on the pullback."""
    bars = make_bars([100, 118, 106, 105], opens=[100, 100, 115, 106], highs=[100, 120, 116, 107],
                     lows=[100, 100, 105, 104])
    res = _run(_spec(ENTER_FIRST, {"trailing_stop": {"value": 0.10}}), bars)
    t = res.trades.iloc[0]
    assert t["exit_reason"] == "trailing_stop" and t["exit_price"] == pytest.approx(108.0)


def test_same_bar_reversal_long_to_short():
    """Exit long and enter short on the same bar when both signals fire."""
    spec = _spec(
        {
            "long_entry": {"op": "gt", "left": {"price": "close"}, "right": {"const": 105}},
            "long_exit": {"op": "lt", "left": {"price": "close"}, "right": {"const": 95}},
            "short_entry": {"op": "lt", "left": {"price": "close"}, "right": {"const": 95}},
            "short_exit": {"op": "gt", "left": {"price": "close"}, "right": {"const": 105}},
        },
        {"allow_short": True},
    )
    bars = make_bars([100, 106, 104, 94, 93, 107, 108])
    res = _run(spec, bars)
    trades = res.trades
    assert list(trades["direction"]) == ["long", "short", "long"]
    assert trades.iloc[0]["exit_time"] == trades.iloc[1]["entry_time"] == bars.index[3]
    assert trades.iloc[1]["exit_time"] == trades.iloc[2]["entry_time"] == bars.index[5]
    # Short from 94 to 107 loses; the reversal is sized from equity after the long's loss.
    assert trades.iloc[1]["net_pnl"] == pytest.approx((94 - 107) * trades.iloc[1]["quantity"])
    assert trades.iloc[1]["quantity"] == int((100_000 + trades.iloc[0]["net_pnl"]) * 0.5 // 94)


def test_commission_and_accounting_reconcile():
    """Final equity equals initial capital plus net trade PnL; commissions are charged per fill."""
    bars = random_walk(400, seed=3)
    res = _run(load_preset("sma_crossover")["spec"] | {"parameter_constraints": []}, bars, commission=0.001)
    # run_nautilus already asserts engine balance == reconstructed equity; check trade-level totals too.
    assert res.equity["equity"].iloc[-1] == pytest.approx(100_000 + res.trades["net_pnl"].sum(), abs=0.05)
    assert (res.fills["commission"] > 0).all()


@pytest.mark.parametrize("preset_id", ORDER)
def test_no_fill_before_decision_bar(preset_id):
    """Every fill happens at or after the close of a bar that existed (no early fills)."""
    bars = random_walk(800, seed=11)
    res = _run(load_preset(preset_id)["spec"], bars)
    assert res.fills["ts"].isin(bars.index).all()
    entries = res.fills[res.fills["reason"] == "entry"]
    plan = compile_plan(load_preset(preset_id)["spec"], None, bars, trade_start=bars.index[0])
    sig = plan.signals
    for ts, side in zip(entries["ts"], entries["side"]):
        col = "long_entry" if side == "BUY" else "short_entry"
        assert sig.loc[ts, col], f"entry at {ts} without a {col} signal on that bar"

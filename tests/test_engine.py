"""Engine integration tests with hand-computed expectations (docs/DESIGN.md §5.10).

Bar fill rules under test are NautilusTrader's documented behaviour: a stop that
the bar moves through intrabar fills at the trigger price; a stop the bar opens
beyond fills at the open (gap). With ``on_close`` timing, market orders decided on
a bar fill at its close; with ``next_open`` they fill at the next bar's open, and
slippage applies to market orders only.
"""

import pandas as pd
import pytest

from backtest_lab.compiler.compile import compile_plan
from backtest_lab.engine.nautilus_backend import run_nautilus
from backtest_lab.data.bars import session_open_ts
from backtest_lab.presets import ORDER, load_preset
from backtest_lab.spec.models import RunConfig
from tests.conftest import make_bars, random_walk


def _spec(rules: dict, risk: dict | None = None, size: float = 0.5) -> dict:
    """Minimal spec with the given rules and risk block."""
    return {"metadata": {"name": "t"}, "rules": rules, "risk": risk or {}, "sizing": {"value": size}}


def _run(spec: dict, bars: pd.DataFrame, capital: float = 100_000, commission: float = 0.0,
         timing: str = "on_close", slippage: float = 0.0, spread: float = 0.0):
    """Compile and run with trading from the first bar (defaults: close fills, no costs)."""
    plan = compile_plan(spec, None, bars, trade_start=bars.index[0])
    run = RunConfig(symbol="TEST", initial_capital=capital, commission_pct=commission, fill_timing=timing,
                    slippage_bps=slippage, spread_bps=spread)
    return run_nautilus("TEST", bars, plan, run)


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


# --- next-open execution and slippage -------------------------------------------------------------


def test_next_open_entry_fills_at_next_bars_open():
    """A signal on bar 0's close fills at bar 1's open, at bar 1's session-open timestamp."""
    bars = make_bars([100, 103, 104, 105], opens=[99, 102, 103.5, 104.5])
    res = _run(_spec(ENTER_FIRST), bars, timing="next_open")
    first = res.fills.iloc[0]
    assert first["price"] == 102
    assert first["ts"] == session_open_ts(bars.index, "TEST")[1]
    assert bars.index[0] < first["ts"] < bars.index[1]
    # Sized with the open price it actually trades at: floor(50_000 / 102) shares.
    assert first["quantity"] == 490


def test_slippage_and_spread_apply_to_market_orders():
    """50 bps slippage + 20 bps spread costs 60 bps per side on market orders."""
    spec = _spec({"long_entry": {"op": "always"},
                  "long_exit": {"op": "lt", "left": {"price": "close"}, "right": {"const": 101}}})
    bars = make_bars([100, 103, 100, 99, 98], opens=[100, 102, 102, 98, 99])
    res = _run(spec, bars, timing="next_open", slippage=50, spread=20)
    buy, sell = res.fills.iloc[0], res.fills.iloc[1]
    assert buy["price"] == pytest.approx(102 * 1.006)
    assert sell["reason"] == "signal" and sell["price"] == pytest.approx(98 * (1 - 0.006))


def test_stop_and_target_are_not_slipped():
    """Stops fill at the trigger (intrabar) and targets at the limit, even with slippage configured."""
    stop = make_bars([100, 102, 97, 97], opens=[100, 102, 101, 97], highs=[100, 103, 102, 98], lows=[100, 101, 96, 96])
    res = _run(_spec(ENTER_FIRST, {"stop_loss": {"value": 0.05}}), stop, timing="next_open", slippage=50)
    entry = res.fills.iloc[0]["price"]
    t = res.trades.iloc[0]
    assert t["exit_reason"] == "stop_loss" and t["exit_price"] == pytest.approx(round(entry * 0.95, 4))
    target = make_bars([100, 102, 104, 104], opens=[100, 102, 103, 104], highs=[100, 103, 106, 105], lows=[100, 101, 102, 103])
    res = _run(_spec(ENTER_FIRST, {"take_profit": {"value": 0.03}}), target, timing="next_open", slippage=50)
    entry = res.fills.iloc[0]["price"]
    t = res.trades.iloc[0]
    assert t["exit_reason"] == "take_profit" and t["exit_price"] == pytest.approx(round(entry * 1.03, 4))


def test_stop_gap_at_open_fills_at_open():
    """A stop gapped through at the open fills at the open (the open quote is the first price)."""
    bars = make_bars([100, 102, 91, 91], opens=[100, 102, 90, 91], highs=[100, 103, 92, 92], lows=[100, 101, 89, 90])
    res = _run(_spec(ENTER_FIRST, {"stop_loss": {"value": 0.05}}), bars, timing="next_open")
    t = res.trades.iloc[0]
    assert t["exit_reason"] == "stop_loss" and t["exit_price"] == 90


def test_signal_on_last_bar_is_not_executed():
    """There is no next open after the last bar, so its signals cannot trade."""
    spec = _spec({"long_entry": {"op": "gt", "left": {"price": "close"}, "right": {"const": 104}}})
    bars = make_bars([100, 101, 102, 105])
    res = _run(spec, bars, timing="next_open")
    assert res.fills.empty and res.trades.empty


def test_full_size_entry_is_not_rejected_by_costs():
    """Sizing at 100% of equity leaves room for slippage and commission, so the order is accepted."""
    bars = make_bars([100, 101, 102, 103])
    res = _run(_spec(ENTER_FIRST, size=1.0), bars, commission=0.001, timing="next_open", slippage=20)
    assert not res.warnings, res.warnings
    assert len(res.trades) == 1 and res.equity["cash"].min() >= 0


@pytest.mark.parametrize("preset_id", ORDER)
def test_next_open_never_fills_before_the_decision(preset_id):
    """Every entry fills strictly after the close of the bar whose signal triggered it, at the next open."""
    bars = random_walk(800, seed=5)
    spec = load_preset(preset_id)["spec"]
    res = _run(spec, bars, timing="next_open", slippage=5)
    plan = compile_plan(spec, None, bars, trade_start=bars.index[0])
    opens = session_open_ts(bars.index, "TEST")
    for ts, side, reason in zip(res.fills["ts"], res.fills["side"], res.fills["reason"]):
        if reason != "entry":
            continue
        i = opens.get_loc(ts)  # entries happen exactly at a session open
        col = "long_entry" if side == "BUY" else "short_entry"
        assert plan.signals[col].iloc[i - 1], f"{preset_id}: entry at {ts} without a {col} signal on the prior bar"


def test_next_open_reversal_executes_at_one_open():
    """Exit long and enter short at the same next open, sized from equity after the exit."""
    spec = _spec(
        {
            "long_entry": {"op": "gt", "left": {"price": "close"}, "right": {"const": 105}},
            "long_exit": {"op": "lt", "left": {"price": "close"}, "right": {"const": 95}},
            "short_entry": {"op": "lt", "left": {"price": "close"}, "right": {"const": 95}},
            "short_exit": {"op": "gt", "left": {"price": "close"}, "right": {"const": 105}},
        },
        {"allow_short": True},
    )
    bars = make_bars([100, 106, 104, 94, 93, 107, 108], opens=[100, 101, 105, 103, 93.5, 94, 106])
    res = _run(spec, bars, timing="next_open")
    trades = res.trades
    assert list(trades["direction"]) == ["long", "short", "long"]
    opens = session_open_ts(bars.index, "TEST")
    # Long entered at bar 2's open (signal on bar 1), reversed at bar 4's open (signal on bar 3).
    assert trades.iloc[0]["entry_time"] == opens[2] and trades.iloc[0]["entry_price"] == 105
    assert trades.iloc[0]["exit_time"] == trades.iloc[1]["entry_time"] == opens[4]
    assert trades.iloc[1]["entry_price"] == 93.5
    expected_qty = int((100_000 + trades.iloc[0]["net_pnl"]) * 0.5 // 93.5)
    assert trades.iloc[1]["quantity"] == expected_qty

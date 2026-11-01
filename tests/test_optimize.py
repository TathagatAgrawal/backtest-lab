"""Optimization engine tests on synthetic data (no network)."""

import copy

import pandas as pd
import pytest

from backtest_lab.optimize.engine import assess, make_segments, run_optimization
from backtest_lab.optimize.models import OptimizationConfig, SpaceError, Validation, grid_size, search_space
from backtest_lab.presets import load_preset
from backtest_lab.runner import execute_backtest, simulate_window
from backtest_lab.settings import data_dir
from backtest_lab.spec.models import RunConfig
from backtest_lab.spec.validate import validate_spec
from backtest_lab.store.db import Store
from tests.conftest import random_walk

RUN = {"symbol": "SPY", "start": "2015-06-01", "commission_pct": 0.0005, "slippage_bps": 5}


def _sma_spec() -> dict:
    """SMA crossover without the stop parameter, for a small 2-D space."""
    spec = copy.deepcopy(load_preset("sma_crossover")["spec"])
    spec["parameters"].pop("sl_pct")
    spec["risk"] = {"allow_short": False}
    return spec


def _cfg(**kw) -> dict:
    """An optimization config over fast/slow with sensible defaults."""
    base = {"method": "grid", "objective": "sharpe", "top_k": 2,
            "space": {"fast": {"min": 10, "max": 30, "step": 10}, "slow": {"min": 20, "max": 80, "step": 30}},
            "validation": {"mode": "holdout", "train_fraction": 0.7}}
    base.update(kw)
    return base


def test_segments_never_overlap_and_oos_follows_is():
    """Holdout and walk-forward windows are ordered and disjoint; anchored folds start at the beginning."""
    idx = random_walk(1000, seed=1).index
    h = make_segments(idx, OptimizationConfig(validation=Validation(mode="holdout", train_fraction=0.7)))
    assert len(h) == 1 and h[0].is_end < h[0].oos_start and h[0].oos_end == idx[-1]
    wf = make_segments(idx, OptimizationConfig(validation=Validation(mode="walk_forward", folds=4, oos_fraction=0.4)))
    assert len(wf) == 4
    for a, b in zip(wf, wf[1:]):
        assert a.oos_end < b.oos_start and a.is_start == idx[0]
    for s in wf:
        assert s.is_end < s.oos_start
    rolling = make_segments(idx, OptimizationConfig(validation=Validation(mode="walk_forward", anchored=False)))
    assert rolling[1].is_start > rolling[0].is_start


def test_window_never_sees_later_bars():
    """A window's result is identical whether or not bars after its end exist."""
    bars = random_walk(900, seed=2)
    spec, values = validate_spec(_sma_spec(), {"fast": 10, "slow": 50})
    run = RunConfig(symbol="SPY")
    start, end = bars.index[200], bars.index[600]
    a, _ = simulate_window(spec, values, bars, start, end, run, "SPY", "USD")
    b, _ = simulate_window(spec, values, bars.loc[:end], start, end, run, "SPY", "USD")
    assert a == b


def test_grid_holdout_end_to_end(fake_data):
    """Grid search covers the space, prunes constraint violations, evaluates OOS, and stores every trial."""
    out = run_optimization(_sma_spec(), _cfg(), RUN, "opt_t1")
    s = out["summary"]
    trials = Store(data_dir()).list_trials("opt_t1")
    is_trials = [t for t in trials if t["segment"] == "is"]
    assert len(is_trials) == 9  # 3 fast x 3 slow
    pruned = [t for t in is_trials if t["reason"] and t["reason"].startswith("Parameter constraint")]
    assert {(t["params"]["fast"], t["params"]["slow"]) for t in pruned} == {(20, 20), (30, 20)}  # violate fast < slow
    assert len([t for t in trials if t["segment"] == "oos"]) == 1
    assert s["best_params"]["fast"] < s["best_params"]["slow"]
    assert s["oos"] is not None and s["oos_curve"] and s["badge"]["level"] in ("likely_overfit", "caution", "looks_robust")
    assert s["badge"]["rules"]
    feasible_best = max((t for t in is_trials if t["feasible"]), key=lambda t: t["objective"])
    assert feasible_best["params"] == s["best_params"]


def test_trial_equals_a_normal_backtest(fake_data):
    """Single execution path: the best in-sample trial reproduces a normal backtest over the same dates."""
    out = run_optimization(_sma_spec(), _cfg(validation={"mode": "none"}, top_k=0), RUN, "opt_t2")
    s = out["summary"]
    bt = execute_backtest(_sma_spec(), s["best_params"], RunConfig.model_validate(RUN))
    for k in ("total_return", "sharpe", "max_drawdown", "trades"):
        assert s["best_is"][k] == pytest.approx(bt.metrics[k], rel=1e-9), k


def test_constraints_mark_trials_infeasible(fake_data):
    """Metric constraints are recorded per trial and the best is chosen among feasible ones only."""
    out = run_optimization(_sma_spec(), _cfg(constraints=[{"metric": "trades", "op": ">=", "value": 10_000}]),
                           RUN, "opt_t3")
    assert out["summary"]["best_params"] is None
    trials = Store(data_dir()).list_trials("opt_t3", segment="is")
    assert not any(t["feasible"] for t in trials) and any("trades >=" in (t["reason"] or "") for t in trials)


def test_tpe_and_walk_forward(fake_data):
    """TPE runs the requested number of trials per fold; walk-forward stitches OOS and reports efficiency."""
    cfg = _cfg(method="tpe", n_trials=8, space={}, validation={"mode": "walk_forward", "folds": 3, "oos_fraction": 0.45})
    out = run_optimization(_sma_spec(), cfg, RUN, "opt_t4")
    s = out["summary"]
    trials = Store(data_dir()).list_trials("opt_t4")
    assert sum(1 for t in trials if t["segment"] == "is") <= 3 * 8  # repeats of the same point are not re-run
    assert len(s["folds"]) == 3 and all(f["oos"] is not None for f in s["folds"] if f["best_params"])
    assert s["oos_curve"] and "wfe" in s


def test_space_errors():
    """Unknown parameters and oversized grids are rejected with clear messages."""
    spec, _ = validate_spec(_sma_spec())
    with pytest.raises(SpaceError, match="Unknown parameters"):
        search_space(spec, OptimizationConfig(space={"nope": {}}))
    with pytest.raises(SpaceError, match="declared bounds"):
        search_space(spec, OptimizationConfig(space={"fast": {"min": 1, "max": 10}}))
    dims = search_space(spec, OptimizationConfig())
    assert grid_size(dims) == len(range(5, 101, 5)) * len(range(20, 301, 10))


def test_assess_rules():
    """The badge escalates with the worst fired rule and explains each one."""
    good = assess("holdout", 1.0, 0.9, 40, 0.97, 0.9, None, 100)
    assert good["level"] == "looks_robust"
    assert assess("holdout", 1.0, 0.3, 40, 0.97, 0.9, None, 100)["level"] == "likely_overfit"
    assert assess("holdout", 1.0, 0.9, 40, 0.3, 0.9, None, 100)["level"] == "likely_overfit"
    assert assess("holdout", 1.0, 0.9, 40, 0.97, 0.4, None, 100)["level"] == "likely_overfit"
    caution = assess("none", 1.0, None, None, 0.97, 0.9, None, 100)
    assert caution["level"] == "caution" and "out-of-sample" in caution["rules"][0]["text"]
    assert assess("holdout", 1.0, 0.9, 3, 0.97, 0.9, None, 100)["level"] == "caution"


def test_noise_is_not_called_robust(fake_data):
    """Optimizing on driftless random walks (no edge exists) must not produce a 'looks robust' verdict."""
    levels = []
    for seed in range(5):
        fake_data["SPY"] = random_walk(1500, seed=100 + seed, drift=0.0)
        cfg = _cfg(space={"fast": {"min": 5, "max": 50, "step": 15}, "slow": {"min": 60, "max": 240, "step": 60}},
                   validation={"mode": "holdout", "train_fraction": 0.6})
        out = run_optimization(_sma_spec(), cfg, RUN, f"opt_noise_{seed}")
        levels.append(out["summary"]["badge"]["level"])
    assert levels.count("looks_robust") <= 1, levels

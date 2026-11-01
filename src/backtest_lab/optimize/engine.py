"""Optimization orchestration (docs/DESIGN.md §6). Pure orchestration: no simulation code.

Every trial is an ordinary backtest through ``runner.simulate_window`` (compile ->
NautilusTrader -> metrics), restricted to an in-sample window. The flow:

1. Split the period into segments: none (all in-sample), holdout (train / test), or
   walk-forward (K folds; each trains on the past and tests on the next unseen window).
2. Per segment, search the parameter space with Optuna (grid, random or TPE) using
   ask/tell, maximising the objective on the in-sample window. Trials violating the
   strategy's parameter constraints are pruned; metric constraints mark trials
   infeasible (and guide TPE away from them).
3. Evaluate each segment's best feasible parameters once on its out-of-sample window.
4. Check neighbourhood stability of the top results, compute the deflated Sharpe
   ratio and walk-forward efficiency, and grade overfitting risk with explicit rules.

Trials are written to the store as they complete, so the GUI can show live progress.
"""

from __future__ import annotations

import itertools
import math
import statistics
import time
from dataclasses import dataclass
from typing import Any, Callable

import numpy as np
import optuna
import pandas as pd

from backtest_lab.data.bars import load_bars
from backtest_lab.metrics import return_metrics
from backtest_lab.optimize.dsr import deflated_sharpe_from_trials
from backtest_lab.optimize.models import MAX_GRID, OBJECTIVES, Dim, OptimizationConfig, SpaceError, grid_size, search_space
from backtest_lab.runner import simulate_window
from backtest_lab.settings import data_dir
from backtest_lab.spec.models import RunConfig
from backtest_lab.spec.validate import SpecValidationError, validate_spec, warmup_bars
from backtest_lab.store.db import Store
from backtest_lab.symbols.info import symbol_currency, symbol_info

optuna.logging.set_verbosity(optuna.logging.WARNING)

KEEP_METRICS = ["total_return", "cagr", "sharpe", "sortino", "calmar", "max_drawdown", "volatility_ann", "trades",
                "win_rate", "profit_factor", "exposure", "final_equity", "skew", "kurtosis", "n_returns"]
MIN_WINDOW_BARS = 60
CURVE_POINTS = 600
OOS_MIN_TRADES = 10
Progress = Callable[[float, str], None]


@dataclass
class Segment:
    """An in-sample window and, when validating, the out-of-sample window that follows it."""

    fold: int
    is_start: pd.Timestamp
    is_end: pd.Timestamp
    oos_start: pd.Timestamp | None = None
    oos_end: pd.Timestamp | None = None


def make_segments(index: pd.DatetimeIndex, cfg: OptimizationConfig) -> list[Segment]:
    """Split the tradable bars into validation segments."""
    n = len(index)
    v = cfg.validation
    if v.mode == "none":
        segs = [Segment(0, index[0], index[-1])]
    elif v.mode == "holdout":
        cut = int(n * v.train_fraction)
        segs = [Segment(0, index[0], index[cut - 1], index[cut], index[-1])]
    else:
        oos_n = int(n * v.oos_fraction)
        first_oos = n - oos_n
        per = oos_n // v.folds
        if per < MIN_WINDOW_BARS // 2:
            raise SpaceError(f"Each walk-forward test window would have only {per} bars; use fewer folds, a larger "
                             "test share, or a longer date range.")
        segs = []
        for k in range(v.folds):
            o_start = first_oos + k * per
            o_end = first_oos + (k + 1) * per - 1 if k < v.folds - 1 else n - 1
            i_start = 0 if v.anchored else o_start - first_oos
            segs.append(Segment(k, index[i_start], index[o_start - 1], index[o_start], index[o_end]))
    for s in segs:
        is_bars = int(((index >= s.is_start) & (index <= s.is_end)).sum())
        if is_bars < MIN_WINDOW_BARS:
            raise SpaceError(f"The training window has only {is_bars} bars (need {MIN_WINDOW_BARS}); extend the date range.")
    return segs


def _suggest(trial: optuna.Trial, d: Dim) -> Any:
    """Draw one value for a dimension."""
    if d.kind == "choice":
        return trial.suggest_categorical(d.name, list(d.choices or ()))
    if d.kind == "int":
        return trial.suggest_int(d.name, int(d.low), int(d.high), step=int(d.step or 1))
    if d.step:
        return round(trial.suggest_float(d.name, d.low, d.high, step=d.step), 10)
    return trial.suggest_float(d.name, d.low, d.high)


def _sampler(cfg: OptimizationConfig, fold: int) -> optuna.samplers.BaseSampler:
    """Create the random or TPE sampler for one segment (seeded per fold for reproducibility).

    Grid search does not use Optuna: every combination is enumerated directly (Optuna's
    GridSampler stops the study itself, which is incompatible with ask/tell).
    """
    seed = cfg.seed + fold
    if cfg.method == "random":
        return optuna.samplers.RandomSampler(seed=seed)
    return optuna.samplers.TPESampler(seed=seed, multivariate=True, n_startup_trials=min(10, max(3, cfg.n_trials // 5)),
                                      constraints_func=lambda ft: ft.user_attrs.get("violation", [0.0]))


def _violations(metrics: dict, cfg: OptimizationConfig) -> list[str]:
    """Human-readable descriptions of violated metric constraints."""
    out = []
    for c in cfg.constraints:
        v = metrics.get(c.metric)
        ok = v is not None and (v >= c.value if c.op == ">=" else v <= c.value)
        if not ok:
            out.append(f"{c.metric} {c.op} {c.value:g} (got {'n/a' if v is None else f'{v:.4g}'})")
    return out


def _finite(x: Any) -> bool:
    """True for a real finite number."""
    return isinstance(x, (int, float)) and math.isfinite(x)


def _curve(eq: pd.Series) -> list[list[float]]:
    """Downsample an equity series to [[unix_seconds, value], ...] for charts."""
    step = max(1, len(eq) // CURVE_POINTS)
    pts = eq.iloc[::step]
    if pts.index[-1] != eq.index[-1]:
        pts = pd.concat([pts, eq.iloc[-1:]])
    return [[int(ts.value // 1_000_000_000), round(float(v), 4)] for ts, v in pts.items()]


def assess(mode: str, is_sharpe: float | None, oos_sharpe: float | None, oos_trades: int | None,
           dsr: float | None, stability: float | None, wfe: float | None, n_trials: int) -> dict:
    """Overfitting badge: 'likely_overfit' (red), 'caution' (amber) or 'looks_robust' (green), with reasons."""
    rules: list[dict] = []

    def add(level: str, text: str) -> None:
        """Record a fired rule."""
        rules.append({"level": level, "text": text})

    if mode == "none":
        add("caution", "No out-of-sample validation: every number is in-sample and optimistic. Use a holdout or walk-forward.")
    if not _finite(is_sharpe) or is_sharpe <= 0:
        add("caution", "The best in-sample Sharpe ratio is not positive: no edge was found in this range.")
    elif _finite(oos_sharpe):
        ratio = oos_sharpe / is_sharpe
        txt = f"Out-of-sample Sharpe ({oos_sharpe:.2f}) is {ratio:.0%} of in-sample ({is_sharpe:.2f})."
        if ratio < 0.5:
            add("likely_overfit", txt + " Performance did not hold up on unseen data.")
        elif ratio < 0.75:
            add("caution", txt)
    if mode != "none" and oos_trades is not None and oos_trades < OOS_MIN_TRADES:
        add("caution", f"Only {oos_trades} trades out of sample: too few to judge.")
    if _finite(dsr):
        txt = f"Deflated Sharpe ratio is {dsr:.2f} after {n_trials} trials (probability the best result is not luck)."
        if dsr < 0.5:
            add("likely_overfit", txt)
        elif dsr < 0.9:
            add("caution", txt)
    if _finite(stability):
        txt = f"Neighbouring parameter values reach {stability:.0%} of the best objective (median)."
        if stability < 0.6:
            add("likely_overfit", txt + " The best result is an isolated, fragile peak.")
        elif stability < 0.8:
            add("caution", txt)
    if _finite(wfe) and wfe < 0.6:
        add("caution", f"Walk-forward efficiency is {wfe:.0%} (out-of-sample CAGR vs in-sample).")
    level = ("likely_overfit" if any(r["level"] == "likely_overfit" for r in rules)
             else "caution" if rules else "looks_robust")
    if level == "looks_robust":
        rules.append({"level": "looks_robust", "text": "Out-of-sample results, deflated Sharpe and parameter stability "
                                                       "are all within healthy ranges."})
    return {"level": level, "rules": rules}


def run_optimization(spec_raw: dict, cfg_raw: dict, run_raw: dict, opt_id: str, progress: Progress | None = None) -> dict:
    """Run an optimization end to end; trials are stored as they finish. Returns fields for the record."""
    t_start = time.time()
    report = progress or (lambda frac, msg: None)
    spec, base = validate_spec(spec_raw)
    cfg = OptimizationConfig.model_validate(cfg_raw)
    run = RunConfig.model_validate(run_raw)
    dims = search_space(spec, cfg)
    if cfg.method == "grid":
        per_fold = grid_size(dims)
        if per_fold > MAX_GRID:
            raise SpaceError(f"The grid has {per_fold:,} combinations (limit {MAX_GRID:,}); widen steps or use TPE/random.")
    else:
        per_fold = cfg.n_trials
    store = Store(data_dir())
    symbol = run.symbol.upper()
    report(0.0, "Loading market data")
    currency = symbol_currency(symbol)
    meta = symbol_info(symbol, online=False)
    upper = {**base, **{d.name: (int(d.high) if d.kind == "int" else d.high) for d in dims if d.kind != "choice"}}
    try:
        warm = warmup_bars(spec, upper)
    except Exception:
        warm = warmup_bars(spec, base)
    bars, first = load_bars(symbol, run.start, run.end, warm)
    index = bars.index[bars.index >= first]
    segs = make_segments(index, cfg)
    single = len(segs) == 1
    n_numeric = sum(1 for d in dims if d.kind != "choice")
    total = len(segs) * per_fold + sum(1 for s in segs if s.oos_start is not None) + (cfg.top_k * 2 * n_numeric if single else 0)
    state = {"done": 0, "number": 0, "flushed": time.time()}
    buffer: list[dict] = []
    is_cache: dict[tuple, dict | None] = {}

    def flush(force: bool = False) -> None:
        """Write buffered trials to the store."""
        if buffer and (force or len(buffer) >= 25 or time.time() - state["flushed"] > 1.5):
            store.add_trials(opt_id, list(buffer))
            buffer.clear()
            state["flushed"] = time.time()

    def evaluate(params: dict, seg: Segment, segment: str) -> tuple[dict | None, pd.Series | None, str | None]:
        """Backtest one parameter set on a segment's IS or OOS window and record it."""
        start, end = (seg.is_start, seg.is_end) if segment != "oos" else (seg.oos_start, seg.oos_end)
        number = state["number"]
        state["number"] += 1
        try:
            _, values = validate_spec(spec, {**base, **params})
        except SpecValidationError as exc:
            reason = "Parameter constraint: " + "; ".join(e.message for e in exc.errors[:2])
            buffer.append({"number": number, "fold": seg.fold, "segment": segment, "params": params, "metrics": None,
                           "objective": None, "feasible": False, "reason": reason})
            return None, None, reason
        metrics, eq = simulate_window(spec, values, bars, start, end, run, symbol, currency)
        kept = {k: (metrics.get(k) if _finite(metrics.get(k)) else None) for k in KEEP_METRICS}
        obj = kept.get(cfg.objective)
        violated = _violations(kept, cfg)
        reason = None if obj is not None else f"{OBJECTIVES[cfg.objective]} is undefined (e.g. no trades)"
        reason = reason or ("; ".join(violated) if violated else None)
        buffer.append({"number": number, "fold": seg.fold, "segment": segment, "params": params, "metrics": kept,
                       "objective": obj, "feasible": obj is not None and not violated, "reason": reason})
        return kept, eq["equity"], reason

    fold_results: list[dict] = []
    grid = ([dict(zip([d.name for d in dims], combo)) for combo in itertools.product(*(d.grid() for d in dims))]
            if cfg.method == "grid" else None)
    for seg in segs:
        study = None if grid else optuna.create_study(direction="maximize", sampler=_sampler(cfg, seg.fold))
        trials: list[tuple[dict, dict | None, bool]] = []
        for i in range(per_fold):
            trial = None if grid else study.ask()
            params = grid[i] if grid else {d.name: _suggest(trial, d) for d in dims}
            key = (seg.fold, tuple(sorted(params.items())))
            if key in is_cache:  # TPE/random can repeat a point on discrete spaces
                metrics = is_cache[key]
                reason = None
            else:
                metrics, _, reason = evaluate(params, seg, "is")
                is_cache[key] = metrics
            obj = metrics.get(cfg.objective) if metrics else None
            feasible = obj is not None and not _violations(metrics, cfg)
            if trial is None:
                pass
            elif metrics is None and reason and reason.startswith("Parameter constraint"):
                study.tell(trial, state=optuna.trial.TrialState.PRUNED)
            elif obj is None:
                study.tell(trial, state=optuna.trial.TrialState.FAIL)
            else:
                trial.set_user_attr("violation", [-1.0] if feasible else [1.0])
                study.tell(trial, obj)
            trials.append((params, metrics, feasible))
            state["done"] += 1
            best = max((m[cfg.objective] for _, m, f in trials if f), default=None)
            report(min(0.97, state["done"] / max(total, 1)),
                   f"{'Fold ' + str(seg.fold + 1) + '/' + str(len(segs)) + ' · ' if not single else ''}"
                   f"trial {i + 1}/{per_fold}" + (f" · best {OBJECTIVES[cfg.objective].lower()} {best:.3g}" if best is not None else ""))
            flush()
        feasible_trials = [(p, m) for p, m, f in trials if f]
        best_params, best_metrics = (max(feasible_trials, key=lambda pm: pm[1][cfg.objective]) if feasible_trials
                                     else (None, None))
        res = {"fold": seg.fold, "is_start": seg.is_start.isoformat(), "is_end": seg.is_end.isoformat(),
               "oos_start": seg.oos_start.isoformat() if seg.oos_start is not None else None,
               "oos_end": seg.oos_end.isoformat() if seg.oos_end is not None else None,
               "best_params": best_params, "best_is": best_metrics, "oos": None, "oos_equity": None,
               "trial_sharpes": [m["sharpe"] for _, m in feasible_trials if _finite(m.get("sharpe"))],
               "n_feasible": len(feasible_trials), "n_trials": len(trials)}
        if best_params is not None and seg.oos_start is not None:
            oos_metrics, oos_eq, _ = evaluate(best_params, seg, "oos")
            state["done"] += 1
            res["oos"], res["oos_equity"] = oos_metrics, oos_eq
        fold_results.append(res)
        flush(force=True)

    # Neighbourhood stability of the top results (single-segment runs).
    stability_by_key: dict[tuple, dict] = {}
    if single and cfg.top_k and fold_results[0]["best_params"] is not None:
        seg = segs[0]
        ranked = sorted(((k, m) for k, m in is_cache.items() if m and _finite(m.get(cfg.objective))
                         and not _violations(m, cfg)), key=lambda km: -km[1][cfg.objective])[: cfg.top_k]
        for key, m in ranked:
            params = dict(key[1])
            neigh_objs = []
            for d in dims:
                for v in d.neighbours(params[d.name]):
                    np_ = {**params, d.name: v}
                    nkey = (seg.fold, tuple(sorted(np_.items())))
                    if nkey not in is_cache:
                        nm, _, _ = evaluate(np_, seg, "neighborhood")
                        is_cache[nkey] = nm
                        state["done"] += 1
                        report(min(0.98, state["done"] / max(total, 1)), "Checking parameter stability")
                        flush()
                    nm = is_cache[nkey]
                    if nm is not None and _finite(nm.get(cfg.objective)):
                        neigh_objs.append(nm[cfg.objective])
            peak = m[cfg.objective]
            med = statistics.median(neigh_objs) if neigh_objs else None
            stab = (med / peak) if (med is not None and peak > 0) else None
            stability_by_key[key] = {"params": params, "objective": peak, "neighbour_median": med, "stability": stab,
                                     "robust_score": (0.5 * peak + 0.5 * med) if med is not None else None,
                                     "neighbours": len(neigh_objs)}
        flush(force=True)

    # Summary ------------------------------------------------------------------------------------------
    chosen = fold_results[-1]  # walk-forward recommends the most recent fold's parameters
    best_params, best_is = chosen["best_params"], chosen["best_is"]
    if best_params is None:
        summary = {"objective": cfg.objective, "best_params": None, "best_is": None, "oos": None,
                   "folds": [{k: v for k, v in f.items() if k not in ("oos_equity", "trial_sharpes")} for f in fold_results],
                   "badge": {"level": "caution", "rules": [{"level": "caution", "text": "No parameter set satisfied the "
                             "constraints (or produced trades). Relax the constraints or widen the ranges."}]},
                   "counts": {"trials": state["number"]}}
        return {"summary": summary, "trials_done": state["number"], "currency": currency, "symbol_name": meta.get("name"),
                "duration_ms": int((time.time() - t_start) * 1000)}

    oos, oos_curve, wfe = None, None, None
    if cfg.validation.mode == "holdout" and chosen["oos"] is not None:
        oos = chosen["oos"]
        oos_curve = _curve(chosen["oos_equity"])
    elif cfg.validation.mode == "walk_forward":
        parts = [f["oos_equity"].pct_change().dropna() for f in fold_results if f["oos_equity"] is not None]
        if parts:
            rets = pd.concat(parts)
            stitched = run.initial_capital * (1 + rets).cumprod()
            stitched = pd.concat([pd.Series([run.initial_capital], index=[parts[0].index[0] - pd.Timedelta(seconds=1)]), stitched])
            oos = {k: (v if _finite(v) else None) for k, v in return_metrics(stitched).items()}
            oos["trades"] = int(sum((f["oos"] or {}).get("trades") or 0 for f in fold_results))
            oos_curve = _curve(stitched)
            is_cagrs = [f["best_is"]["cagr"] for f in fold_results if f["best_is"] and _finite(f["best_is"].get("cagr"))]
            mean_is = float(np.mean(is_cagrs)) if is_cagrs else None
            if mean_is and mean_is > 0 and _finite(oos.get("cagr")):
                wfe = oos["cagr"] / mean_is
    is_sharpes = [f["best_is"]["sharpe"] for f in fold_results if f["best_is"] and _finite(f["best_is"].get("sharpe"))]
    is_sharpe = float(np.mean(is_sharpes)) if is_sharpes else None
    dsr = deflated_sharpe_from_trials(best_is.get("sharpe"), chosen["trial_sharpes"], best_is.get("n_returns") or 0,
                                      best_is.get("skew"), best_is.get("kurtosis"))
    best_key = (0, tuple(sorted(best_params.items())))
    stab = stability_by_key.get(best_key, {}).get("stability") if single else None
    badge = assess(cfg.validation.mode, is_sharpe, (oos or {}).get("sharpe"), (oos or {}).get("trades"), dsr, stab, wfe,
                   chosen["n_trials"])
    summary = {
        "objective": cfg.objective,
        "objective_label": OBJECTIVES[cfg.objective],
        "best_params": best_params,
        "best_is": best_is,
        "oos": oos,
        "oos_curve": oos_curve,
        "dsr": dsr,
        "wfe": wfe,
        "stability": stab,
        "top_robust": sorted(stability_by_key.values(), key=lambda r: -(r["robust_score"] if r["robust_score"] is not None
                                                                        else -1e18)),
        "folds": [{k: v for k, v in f.items() if k not in ("oos_equity", "trial_sharpes")} for f in fold_results],
        "badge": badge,
        "counts": {"trials": state["number"], "per_fold": per_fold, "folds": len(segs),
                   "feasible": sum(f["n_feasible"] for f in fold_results)},
        "dims": [{"name": d.name, "kind": d.kind, "low": d.low, "high": d.high, "step": d.step,
                  "choices": list(d.choices) if d.choices else None} for d in dims],
    }
    report(1.0, "Done")
    return {"summary": summary, "trials_done": state["number"], "currency": currency, "symbol_name": meta.get("name"),
            "duration_ms": int((time.time() - t_start) * 1000)}

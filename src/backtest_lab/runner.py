"""Backtest orchestration: data -> compile -> engine -> metrics -> CSV results.

``execute_backtest`` is a pure function of its inputs (plus the bar cache) and is
safe to run in a worker process; it is the single execution path used by the API.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

from backtest_lab import __version__
from backtest_lab.compiler.compile import compile_plan
from backtest_lab.data.bars import load_bars
from backtest_lab.engine.nautilus_backend import run_nautilus
from backtest_lab.metrics import return_metrics, trade_metrics
from backtest_lab.spec.models import RunConfig
from backtest_lab.spec.validate import validate_spec, warmup_bars

def assumptions(run: RunConfig) -> dict[str, str]:
    """Human-readable execution assumptions for this run, shown on every report."""
    if run.fill_timing == "next_open":
        timing = ("Signals are evaluated at each bar's close using only that bar and earlier data; orders are "
                  "submitted at the next bar's open and fill at the open price (plus slippage).")
    else:
        timing = ("Signals are evaluated at each bar's close; market orders fill at that same close "
                  "(optimistic: in reality you cannot see the close and trade at it).")
    cost = run.slippage_bps + run.spread_bps / 2
    return {
        "engine": "NautilusTrader (event-driven, bar-based execution)",
        "fill_timing": timing,
        "slippage": (f"{run.slippage_bps:g} bps slippage + {run.spread_bps / 2:g} bps half-spread = {cost:g} bps against "
                     "every market order (entries, signal exits, end-of-test close)."),
        "commission": f"{run.commission_pct * 100:g}% of traded value per fill.",
        "stops_and_targets": ("Native engine orders anchored to the entry fill price. An intrabar move fills at the "
                              "stop/limit price; a gap fills at the open. No extra slippage on stops (optimistic)."),
        "intrabar_path": "Within a bar the engine visits the high or low nearest the open first (adaptive heuristic).",
        "sizing": "Percent of equity in whole shares, net of expected costs; entries only when flat.",
        "data": "Yahoo Finance daily bars, split- and dividend-adjusted (total return). Personal use only.",
        "shorts": "Margin account at 1x leverage when shorting is enabled; no borrow costs.",
        "end_of_test": "Open positions are closed at the last bar's close.",
    }


@dataclass
class BacktestOutput:
    """Everything a completed backtest produces."""

    metrics: dict
    benchmark_metrics: dict
    trades: pd.DataFrame
    equity: pd.DataFrame
    fills: pd.DataFrame
    warnings: list[dict]
    manifest: dict


def execute_backtest(spec_raw: dict, params: dict | None, run: RunConfig) -> BacktestOutput:
    """Run one backtest end to end and return in-memory results."""
    spec, values = validate_spec(spec_raw, params)
    warm = warmup_bars(spec, values)
    bars, first = load_bars(run.symbol, run.start, run.end, warm)
    plan = compile_plan(spec, values, bars, trade_start=first)
    result = run_nautilus(run.symbol.upper(), bars, plan, run)
    window = bars.loc[bars.index >= first]
    equity = result.equity.copy()
    bench = run.initial_capital * window["close"] / window["close"].iloc[0]
    equity["benchmark_equity"] = bench
    equity["drawdown_pct"] = equity["equity"] / equity["equity"].cummax() - 1
    metrics = {**return_metrics(equity["equity"], bench), **trade_metrics(result.trades, result.engine_stats, equity)}
    bench_metrics = return_metrics(bench)
    run_warnings = list(result.warnings)
    if warm and bars.index.get_loc(first) < warm:
        run_warnings.append({"code": "W_SHORT_WARMUP",
                             "message": f"Only {bars.index.get_loc(first)} bars of history before the start date; "
                                        f"indicators need {warm}. Early signals may be missing."})
    if metrics["trades"] == 0:
        run_warnings.append({"code": "W_NO_TRADES", "message": "The strategy made no trades in this period."})
    manifest = {
        "app_version": __version__,
        "engine": result.engine,
        "engine_version": result.engine_version,
        "spec": spec.model_dump(mode="json", by_alias=True),
        "params": values,
        "run_config": run.model_dump(mode="json"),
        "data": {
            "provider": "yfinance",
            "adjustment": "total_return",
            "first_bar": window.index[0].isoformat(),
            "last_bar": window.index[-1].isoformat(),
            "bars": len(window),
            "warmup_bars": warm,
        },
        "assumptions": assumptions(run),
        "created_at": dt.datetime.now(dt.UTC).isoformat(),
    }
    return BacktestOutput(metrics, bench_metrics, result.trades, equity, result.fills, run_warnings, manifest)


def _iso(df: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    """Format timestamp columns as ISO-8601 UTC strings with a Z suffix."""
    out = df.copy()
    for c in cols:
        out[c] = pd.to_datetime(out[c], utc=True).dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    return out


def write_results_csv(out: BacktestOutput, folder: Path) -> dict[str, str]:
    """Write results as CSV files (docs/DESIGN.md §7.5) and return {name: filename}."""
    folder.mkdir(parents=True, exist_ok=True)
    eq = out.equity.reset_index()
    files = {
        "trades": _iso(out.trades, ["entry_time", "exit_time"]),
        "equity": _iso(eq, ["ts"]).rename(columns={"ts": "timestamp"}),
        "fills": _iso(out.fills, ["ts"]).rename(columns={"ts": "timestamp"}),
        "metrics": pd.DataFrame([{"key": k, "value": v} for k, v in out.metrics.items()]),
    }
    written = {}
    for name, df in files.items():
        path = folder / f"{name}.csv"
        df.to_csv(path, index=False, float_format=None, lineterminator="\n")
        written[name] = path.name
    return written


def run_and_store(spec_raw: dict, params: dict | None, run: dict[str, Any], folder: str) -> dict:
    """Process-pool entry point: run a backtest, write CSVs, return a JSON-safe summary."""
    out = execute_backtest(spec_raw, params, RunConfig.model_validate(run))
    files = write_results_csv(out, Path(folder))
    return {
        "metrics": out.metrics,
        "benchmark_metrics": out.benchmark_metrics,
        "warnings": out.warnings,
        "manifest": out.manifest,
        "files": files,
    }

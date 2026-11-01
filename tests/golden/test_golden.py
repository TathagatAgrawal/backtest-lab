"""Golden regression tests (docs/DESIGN.md §12.5).

Each preset runs on frozen synthetic data under two execution settings. Its trade
log and headline metrics must match the stored files exactly (to 1e-6). After a
deliberate change (e.g. an engine upgrade), regenerate with
``uv run pytest tests/golden --update-goldens``, review the diff, and explain it in
the commit message.
"""

import io
import json
from pathlib import Path

import pandas as pd
import pytest

from backtest_lab.compiler.compile import compile_plan
from backtest_lab.engine.nautilus_backend import run_nautilus
from backtest_lab.metrics import return_metrics, trade_metrics
from backtest_lab.presets import ORDER, load_preset
from backtest_lab.spec.models import RunConfig
from tests.conftest import random_walk

DATA_DIR = Path(__file__).parent / "data"
BARS = random_walk(2500, seed=21)
CONFIGS = {
    "close_nocost": dict(fill_timing="on_close", slippage_bps=0, commission_pct=0),
    "open_costs": dict(fill_timing="next_open", slippage_bps=5, spread_bps=4, commission_pct=0.0005),
}
TRADE_COLS = ["direction", "entry_time", "entry_price", "exit_time", "exit_price", "quantity", "net_pnl", "exit_reason"]
HEADLINE = ["total_return", "cagr", "sharpe", "sortino", "max_drawdown", "volatility_ann", "trades", "win_rate",
            "profit_factor", "expectancy", "exposure", "final_equity"]


def _result(preset_id: str, cfg: str) -> tuple[str, dict]:
    """Run a preset and return (trades CSV text, headline metrics rounded to 1e-6)."""
    spec = load_preset(preset_id)["spec"]
    plan = compile_plan(spec, None, BARS, trade_start=BARS.index[0])
    res = run_nautilus("TEST", BARS, plan, RunConfig(symbol="TEST", **CONFIGS[cfg]))
    trades = res.trades[TRADE_COLS].copy()
    for c in ("entry_time", "exit_time"):
        trades[c] = pd.to_datetime(trades[c], utc=True).dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    csv = trades.round(6).to_csv(index=False, lineterminator="\n")
    metrics = {**return_metrics(res.equity["equity"]), **trade_metrics(res.trades, res.engine_stats, res.equity)}
    head = {k: (None if metrics.get(k) is None else round(float(metrics[k]), 6)) for k in HEADLINE}
    return csv, head


@pytest.mark.parametrize("cfg", sorted(CONFIGS))
@pytest.mark.parametrize("preset_id", ORDER)
def test_golden(preset_id, cfg, update_goldens):
    """Trades and headline metrics are unchanged from the stored golden results."""
    csv, head = _result(preset_id, cfg)
    csv_path = DATA_DIR / f"{preset_id}__{cfg}.trades.csv"
    json_path = DATA_DIR / f"{preset_id}__{cfg}.metrics.json"
    if update_goldens or not csv_path.exists():
        if not update_goldens:
            pytest.fail(f"Missing golden files for {preset_id}/{cfg}; run with --update-goldens and review them.")
        csv_path.write_text(csv)
        json_path.write_text(json.dumps(head, indent=2, sort_keys=True) + "\n")
        return
    expected_trades = pd.read_csv(csv_path)
    actual_trades = pd.read_csv(io.StringIO(csv))
    pd.testing.assert_frame_equal(actual_trades, expected_trades, check_exact=False, atol=1e-6, rtol=0)
    expected = json.loads(json_path.read_text())
    for k, v in expected.items():
        assert head[k] == pytest.approx(v, abs=1e-6), f"{k}: {head[k]} != golden {v}"

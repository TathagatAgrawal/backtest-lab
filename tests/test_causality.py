"""Look-ahead tests: truncating future data must never change past values (docs/DESIGN.md §12.3)."""

import numpy as np
import pandas as pd
import pytest

from backtest_lab.catalog.indicators import INDICATORS, default_params
from backtest_lab.compiler.compile import compile_plan, price_series
from backtest_lab.presets import ORDER, load_preset
from tests.conftest import random_walk

BARS = random_walk(600, seed=7)
CUTS = [150, 333, 480]


def _inputs(defn, bars: pd.DataFrame) -> dict[str, np.ndarray]:
    """Input arrays for an indicator computed on ``bars``."""
    return {n: price_series(bars, defn.source_default if n == "source" else n) for n in defn.inputs}


@pytest.mark.parametrize("fn", sorted(INDICATORS))
def test_indicator_truncation_invariance(fn):
    """Every catalog indicator is causal: values up to t only depend on data up to t."""
    defn = INDICATORS[fn]
    params = default_params(defn)
    full = defn.compute(_inputs(defn, BARS), params)
    for cut in CUTS:
        part = defn.compute(_inputs(defn, BARS.iloc[:cut]), params)
        for out in defn.outputs:
            np.testing.assert_allclose(part[out], full[out][:cut], rtol=1e-9, atol=1e-9, equal_nan=True,
                                       err_msg=f"{fn}.{out} changed when future data was removed (cut={cut})")


@pytest.mark.parametrize("fn", sorted(INDICATORS))
def test_indicator_poison_pill(fn):
    """An extreme value at bar t must not affect any output before t."""
    defn = INDICATORS[fn]
    params = default_params(defn)
    poisoned = BARS.copy()
    poisoned.iloc[400, :] = poisoned.iloc[400, :] * 1e6
    a = defn.compute(_inputs(defn, BARS), params)
    b = defn.compute(_inputs(defn, poisoned), params)
    for out in defn.outputs:
        np.testing.assert_allclose(a[out][:400], b[out][:400], rtol=1e-9, atol=1e-9, equal_nan=True)


@pytest.mark.parametrize("preset_id", ORDER)
def test_preset_signal_truncation_invariance(preset_id):
    """Compiled signals for every preset are unchanged when future bars are removed."""
    spec = load_preset(preset_id)["spec"]
    full = compile_plan(spec, None, BARS).signals
    for cut in CUTS:
        part = compile_plan(spec, None, BARS.iloc[:cut]).signals
        pd.testing.assert_frame_equal(part, full.iloc[:cut])


def test_warmup_is_never_traded():
    """Signals before trade_start are forced off."""
    spec = load_preset("buy_and_hold")["spec"]
    start = BARS.index[100]
    plan = compile_plan(spec, None, BARS, trade_start=start)
    assert not plan.signals.loc[plan.signals.index < start].any().any()
    assert plan.signals.loc[start, "long_entry"]

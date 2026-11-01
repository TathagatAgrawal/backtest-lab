"""Tests for spec parsing, semantic validation and parameter resolution."""

import copy

import pytest

from backtest_lab.presets import ORDER, load_preset
from backtest_lab.spec.validate import SpecValidationError, validate_spec


def _sma() -> dict:
    """A mutable copy of the SMA crossover preset spec."""
    return copy.deepcopy(load_preset("sma_crossover")["spec"])


def _codes(exc: SpecValidationError) -> set[str]:
    """Error codes in a validation failure."""
    return {e.code for e in exc.errors}


@pytest.mark.parametrize("preset_id", ORDER)
def test_presets_are_valid(preset_id):
    """Every shipped preset validates with its defaults."""
    spec, params = validate_spec(load_preset(preset_id)["spec"])
    assert spec.metadata.preset_id == preset_id
    assert set(params) == set(spec.parameters)


def test_unknown_parameter_reference_has_hint_and_location():
    """A typo in a parameter reference points at the exact node and suggests the fix."""
    spec = _sma()
    spec["indicators"][0]["params"]["length"] = {"param": "fats"}
    with pytest.raises(SpecValidationError) as ei:
        validate_spec(spec)
    err = next(e for e in ei.value.errors if e.code == "unknown_parameter")
    assert err.loc == ("indicators", 0, "params", "length", "param")
    assert "fast" in err.hint


def test_negative_shift_is_rejected():
    """Look-ahead via negative shift cannot be expressed."""
    spec = _sma()
    spec["rules"]["long_entry"]["left"]["shift"] = -1
    with pytest.raises(SpecValidationError) as ei:
        validate_spec(spec)
    assert any("shift" in map(str, e.loc) for e in ei.value.errors)


def test_unknown_indicator_and_extra_fields():
    """Unknown catalog functions and unknown fields are both reported."""
    spec = _sma()
    spec["indicators"][0]["fn"] = "SMAA"
    spec["bogus"] = 1
    with pytest.raises(SpecValidationError) as ei:
        validate_spec(spec)
    assert "extra_forbidden" in _codes(ei.value)
    spec.pop("bogus")
    with pytest.raises(SpecValidationError) as ei:
        validate_spec(spec)
    err = next(e for e in ei.value.errors if e.code == "unknown_indicator")
    assert "SMA" in err.hint


def test_multi_output_indicator_requires_output():
    """Referencing BBANDS without an output is an error listing the outputs."""
    spec = copy.deepcopy(load_preset("bollinger_breakout")["spec"])
    del spec["rules"]["long_exit"]["right"]["output"]
    with pytest.raises(SpecValidationError) as ei:
        validate_spec(spec)
    err = next(e for e in ei.value.errors if e.code == "output_required")
    assert "upper" in err.hint


def test_short_rules_require_allow_short():
    """Short rules without allow_short are rejected rather than silently ignored."""
    spec = copy.deepcopy(load_preset("macd_trend")["spec"])
    spec["risk"]["allow_short"] = False
    with pytest.raises(SpecValidationError) as ei:
        validate_spec(spec)
    assert "shorts_disabled" in _codes(ei.value)


def test_param_overrides_range_type_and_constraints():
    """Overrides are range-checked, type-checked and constraint-checked."""
    spec = _sma()
    _, params = validate_spec(spec, {"fast": 20, "slow": 100})
    assert params["fast"] == 20 and params["slow"] == 100
    for override, code in [({"fast": 1000}, "out_of_range"), ({"fast": 2.5}, "invalid_type"),
                           ({"fast": 100, "slow": 50}, "constraint_violated"), ({"nope": 1}, "unknown_parameter")]:
        with pytest.raises(SpecValidationError) as ei:
            validate_spec(spec, override)
        assert code in _codes(ei.value), override


def test_no_entry_rule():
    """A strategy must have at least one entry rule."""
    spec = _sma()
    spec["rules"] = {"long_exit": spec["rules"]["long_exit"]}
    with pytest.raises(SpecValidationError) as ei:
        validate_spec(spec)
    assert "no_entry_rule" in _codes(ei.value)

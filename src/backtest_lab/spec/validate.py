"""Semantic validation and parameter resolution for strategy specs.

Pydantic checks shape; this module checks meaning: references resolve, values are
in range, multi-output indicators name an output, shorts are enabled when short
rules exist, and parameter constraints hold. Every problem becomes a
``SpecError`` with a JSON path (``loc``), a stable ``code`` and an actionable
``hint`` so both the GUI and coding agents can fix specs without guesswork.
"""

from __future__ import annotations

import difflib
import math
import operator
import re
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from backtest_lab.catalog.indicators import INDICATORS
from backtest_lab.spec.models import (
    PRICE_FIELDS,
    AllNode,
    AlwaysNode,
    AnyNode,
    CompareNode,
    ConstOperand,
    IndOperand,
    NotNode,
    ParamOperand,
    ParamRef,
    PriceOperand,
    StrategySpec,
    TrendNode,
)

Loc = tuple[str | int, ...]


@dataclass
class SpecError:
    """One validation problem, located precisely in the spec."""

    loc: Loc
    code: str
    message: str
    hint: str | None = None

    def as_dict(self) -> dict:
        """Serialise for problem+json responses."""
        return {"loc": list(self.loc), "code": self.code, "message": self.message, "hint": self.hint}


@dataclass
class SpecValidationError(Exception):
    """Raised when a spec (or its parameter overrides) is invalid."""

    errors: list[SpecError] = field(default_factory=list)

    def __str__(self) -> str:
        """Summarise the first few errors."""
        return "; ".join(f"{'.'.join(map(str, e.loc))}: {e.message}" for e in self.errors[:5])


_CONSTRAINT_RE = re.compile(r"^\s*([A-Za-z_]\w*)\s*(<=|>=|<|>|==|!=)\s*([A-Za-z_]\w*|-?\d+(?:\.\d+)?)\s*$")
_OPS = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge, "==": operator.eq, "!=": operator.ne}


def _suggest(name: str, options: list[str]) -> str:
    """Return a 'did you mean' hint listing valid options."""
    close = difflib.get_close_matches(name, options, n=1)
    listed = ", ".join(sorted(options)) or "(none)"
    return (f"Did you mean '{close[0]}'? " if close else "") + f"Valid options: {listed}."


def _pydantic_errors(exc: ValidationError) -> list[SpecError]:
    """Convert Pydantic errors into SpecErrors, dropping noisy union-branch paths."""
    out: list[SpecError] = []
    seen: set[tuple] = set()
    for e in exc.errors():
        loc = tuple(p for p in e["loc"] if not (isinstance(p, str) and ("Node" in p or "Operand" in p or "[" in p)))
        key = (loc, e["type"])
        if key in seen:
            continue
        seen.add(key)
        out.append(SpecError(loc, e["type"], e["msg"]))
    return out


def resolve_params(spec: StrategySpec, overrides: dict[str, Any] | None) -> tuple[dict[str, Any], list[SpecError]]:
    """Merge parameter defaults with overrides, type-checking and range-checking each value."""
    errors: list[SpecError] = []
    values: dict[str, Any] = {}
    overrides = overrides or {}
    for name in overrides:
        if name not in spec.parameters:
            errors.append(
                SpecError(("params", name), "unknown_parameter", f"Parameter '{name}' is not declared.",
                          _suggest(name, list(spec.parameters)))
            )
    for name, pdef in spec.parameters.items():
        loc: Loc = ("parameters", name)
        if pdef.type in ("int", "float") and (pdef.min is None or pdef.max is None):
            errors.append(SpecError(loc, "missing_range", f"Numeric parameter '{name}' needs 'min' and 'max'."))
            continue
        if pdef.type == "choice" and not pdef.choices:
            errors.append(SpecError(loc, "missing_choices", f"Choice parameter '{name}' needs 'choices'."))
            continue
        raw = overrides.get(name, pdef.default)
        vloc = ("params", name) if name in overrides else (*loc, "default")
        try:
            if pdef.type == "int":
                if isinstance(raw, bool) or float(raw) != int(float(raw)):
                    raise ValueError
                val: Any = int(float(raw))
            elif pdef.type == "float":
                if isinstance(raw, bool):
                    raise ValueError
                val = float(raw)
                if not math.isfinite(val):
                    raise ValueError
            elif pdef.type == "bool":
                if not isinstance(raw, bool):
                    raise ValueError
                val = raw
            else:
                val = str(raw)
        except (TypeError, ValueError):
            errors.append(SpecError(vloc, "invalid_type", f"'{name}' must be a {pdef.type}; got {raw!r}."))
            continue
        if pdef.type in ("int", "float") and not (pdef.min <= val <= pdef.max):
            errors.append(
                SpecError(vloc, "out_of_range", f"'{name}' must be between {pdef.min:g} and {pdef.max:g}; got {val}.")
            )
            continue
        if pdef.type == "choice" and val not in (pdef.choices or []):
            errors.append(SpecError(vloc, "invalid_choice", f"'{name}' must be one of {pdef.choices}; got {val!r}."))
            continue
        values[name] = val
    return values, errors


def _num(value: Any, params: dict[str, Any], spec: StrategySpec, loc: Loc, errors: list[SpecError]) -> float | None:
    """Resolve a literal-or-ParamRef numeric slot, recording errors."""
    if isinstance(value, ParamRef):
        if value.param not in spec.parameters:
            errors.append(SpecError((*loc, "param"), "unknown_parameter", f"Parameter '{value.param}' is not declared.",
                                    _suggest(value.param, list(spec.parameters))))
            return None
        if spec.parameters[value.param].type not in ("int", "float"):
            errors.append(SpecError((*loc, "param"), "invalid_type", f"Parameter '{value.param}' is not numeric."))
            return None
        return params.get(value.param)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        errors.append(SpecError(loc, "invalid_type", f"Expected a number; got {value!r}."))
        return None
    return float(value)


def _check_indicators(spec: StrategySpec, params: dict, errors: list[SpecError]) -> None:
    """Validate indicator ids, functions, arguments and input references."""
    ids = [n.id for n in spec.indicators]
    for i, node in enumerate(spec.indicators):
        loc: Loc = ("indicators", i)
        if ids.count(node.id) > 1:
            errors.append(SpecError((*loc, "id"), "duplicate_id", f"Indicator id '{node.id}' is used more than once."))
        if node.id in PRICE_FIELDS:
            errors.append(SpecError((*loc, "id"), "reserved_id", f"'{node.id}' is a price field name; pick another id."))
        defn = INDICATORS.get(node.fn)
        if defn is None:
            errors.append(SpecError((*loc, "fn"), "unknown_indicator", f"Unknown indicator '{node.fn}'.",
                                    _suggest(node.fn, list(INDICATORS)) + " See GET /api/v1/catalog/indicators."))
            continue
        known = {p.name: p for p in defn.params}
        for pname, pval in node.params.items():
            ploc = (*loc, "params", pname)
            if pname not in known:
                errors.append(SpecError(ploc, "unknown_argument", f"{node.fn} has no argument '{pname}'.",
                                        _suggest(pname, list(known))))
                continue
            val = _num(pval, params, spec, ploc, errors)
            ps = known[pname]
            if val is not None and ps.min is not None and not (ps.min <= val <= ps.max):
                errors.append(SpecError(ploc, "out_of_range",
                                        f"{node.fn}.{pname} must be between {ps.min:g} and {ps.max:g}; got {val:g}."))
            if val is not None and ps.type == "int" and val != int(val):
                errors.append(SpecError(ploc, "invalid_type", f"{node.fn}.{pname} must be an integer; got {val:g}."))
        for iname, src in node.inputs.items():
            iloc = (*loc, "inputs", iname)
            if iname != "source" or "source" not in defn.inputs:
                errors.append(SpecError(iloc, "unknown_input", f"{node.fn} has no selectable input '{iname}'.",
                                        "Only 'source' is selectable, and only for indicators that take one."))
                continue
            if src in PRICE_FIELDS:
                continue
            ref, _, out = src.partition(".")
            target = next((n for n in spec.indicators[:i] if n.id == ref), None)
            if target is None:
                errors.append(SpecError(iloc, "unknown_source", f"Source '{src}' is not a price field or an earlier indicator.",
                                        f"Price fields: {', '.join(PRICE_FIELDS)}. Indicators must be listed before they are used."))
                continue
            tdef = INDICATORS.get(target.fn)
            if tdef and (out or "value") not in tdef.outputs:
                errors.append(SpecError(iloc, "unknown_output", f"Indicator '{ref}' has no output '{out or 'value'}'.",
                                        f"Outputs of {target.fn}: {', '.join(tdef.outputs)}."))


def _check_operand(op: Any, spec: StrategySpec, params: dict, loc: Loc, errors: list[SpecError]) -> None:
    """Validate one operand of a condition."""
    if isinstance(op, IndOperand):
        node = next((n for n in spec.indicators if n.id == op.ind), None)
        if node is None:
            errors.append(SpecError((*loc, "ind"), "unknown_indicator_ref", f"No indicator with id '{op.ind}'.",
                                    _suggest(op.ind, [n.id for n in spec.indicators])))
            return
        defn = INDICATORS.get(node.fn)
        if defn is None:
            return
        out = op.output or "value"
        if out not in defn.outputs:
            hint = f"Outputs of {node.fn}: {', '.join(defn.outputs)}."
            code = "output_required" if op.output is None else "unknown_output"
            errors.append(SpecError((*loc, "output"), code, f"'{op.ind}' ({node.fn}) has no output '{out}'.", hint))
    elif isinstance(op, ParamOperand):
        _num(ParamRef(param=op.param), params, spec, loc, errors)
    elif isinstance(op, (PriceOperand, ConstOperand)):
        return


def _check_condition(node: Any, spec: StrategySpec, params: dict, loc: Loc, errors: list[SpecError]) -> None:
    """Recursively validate a condition tree."""
    if isinstance(node, AllNode):
        for i, child in enumerate(node.all):
            _check_condition(child, spec, params, (*loc, "all", i), errors)
    elif isinstance(node, AnyNode):
        for i, child in enumerate(node.any):
            _check_condition(child, spec, params, (*loc, "any", i), errors)
    elif isinstance(node, NotNode):
        _check_condition(node.not_, spec, params, (*loc, "not"), errors)
    elif isinstance(node, CompareNode):
        _check_operand(node.left, spec, params, (*loc, "left"), errors)
        _check_operand(node.right, spec, params, (*loc, "right"), errors)
    elif isinstance(node, TrendNode):
        _check_operand(node.value, spec, params, (*loc, "value"), errors)
        bars = _num(node.bars, params, spec, (*loc, "bars"), errors)
        if bars is not None and (bars < 1 or bars != int(bars)):
            errors.append(SpecError((*loc, "bars"), "out_of_range", f"'bars' must be a whole number >= 1; got {bars:g}."))
    elif isinstance(node, AlwaysNode):
        return


def _check_constraints(spec: StrategySpec, params: dict, errors: list[SpecError]) -> None:
    """Parse and evaluate ``parameter_constraints`` such as ``"fast < slow"``."""
    for i, text in enumerate(spec.parameter_constraints):
        loc: Loc = ("parameter_constraints", i)
        m = _CONSTRAINT_RE.match(text)
        if not m:
            errors.append(SpecError(loc, "invalid_constraint", f"Cannot parse constraint {text!r}.",
                                    "Use the form '<param> <op> <param|number>', e.g. 'fast < slow'."))
            continue
        lhs, op, rhs = m.groups()
        vals = []
        for side in (lhs, rhs):
            if re.fullmatch(r"-?\d+(?:\.\d+)?", side):
                vals.append(float(side))
            elif side in spec.parameters:
                vals.append(params.get(side))
            else:
                errors.append(SpecError(loc, "unknown_parameter", f"Constraint references unknown parameter '{side}'.",
                                        _suggest(side, list(spec.parameters))))
                vals.append(None)
        if None not in vals and not _OPS[op](vals[0], vals[1]):
            errors.append(SpecError(loc, "constraint_violated",
                                    f"Constraint '{text}' is not satisfied ({lhs}={vals[0]:g}, {rhs}={vals[1]:g})."))


def validate_spec(raw: dict | StrategySpec, params: dict[str, Any] | None = None) -> tuple[StrategySpec, dict[str, Any]]:
    """Parse and semantically validate a spec; return it with resolved parameter values.

    Raises ``SpecValidationError`` listing every problem found.
    """
    if isinstance(raw, StrategySpec):
        spec = raw
    else:
        try:
            spec = StrategySpec.model_validate(raw)
        except ValidationError as exc:
            raise SpecValidationError(_pydantic_errors(exc)) from None
    values, errors = resolve_params(spec, params)
    _check_indicators(spec, values, errors)
    rules = spec.rules
    for name in ("long_entry", "long_exit", "short_entry", "short_exit"):
        node = getattr(rules, name)
        if node is not None:
            _check_condition(node, spec, values, ("rules", name), errors)
    if rules.long_entry is None and rules.short_entry is None:
        errors.append(SpecError(("rules",), "no_entry_rule", "The strategy has no entry rule.",
                                "Add rules.long_entry (or rules.short_entry with risk.allow_short=true)."))
    if (rules.short_entry is not None or rules.short_exit is not None) and not spec.risk.allow_short:
        errors.append(SpecError(("rules", "short_entry"), "shorts_disabled", "Short rules are set but shorting is disabled.",
                                "Set risk.allow_short to true, or remove the short rules."))
    for lname in ("stop_loss", "take_profit", "trailing_stop"):
        level = getattr(spec.risk, lname)
        if level is not None:
            v = _num(level.value, values, spec, ("risk", lname, "value"), errors)
            if v is not None and not (0 < v < 1):
                errors.append(SpecError(("risk", lname, "value"), "out_of_range",
                                        f"{lname} must be a fraction between 0 and 1 (0.05 = 5%); got {v:g}."))
    size = _num(spec.sizing.value, values, spec, ("sizing", "value"), errors)
    if size is not None and not (0 < size <= 1):
        errors.append(SpecError(("sizing", "value"), "out_of_range",
                                f"sizing.value must be a fraction in (0, 1]; got {size:g}."))
    _check_constraints(spec, values, errors)
    if errors:
        raise SpecValidationError(errors)
    return spec, values


def warmup_bars(spec: StrategySpec, params: dict[str, Any]) -> int:
    """Return the longest indicator warm-up in bars (sum along source chains)."""
    resolved: dict[str, int] = {}
    for node in spec.indicators:
        defn = INDICATORS[node.fn]
        args = {p.name: p.default for p in defn.params}
        for k, v in node.params.items():
            args[k] = params[v.param] if isinstance(v, ParamRef) else v
        base = 0
        src = node.inputs.get("source", "")
        if src and src not in PRICE_FIELDS:
            base = resolved.get(src.partition(".")[0], 0)
        resolved[node.id] = base + int(defn.warmup(args))
    return max(resolved.values(), default=0)

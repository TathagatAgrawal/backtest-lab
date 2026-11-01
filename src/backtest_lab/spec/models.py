"""Pydantic models for the Stratify Strategy Spec (SSS v1).

This first working version implements the subset described in docs/DESIGN.md §4
that is needed for single-symbol, single-timeframe (daily) strategies:
parameters, indicators, condition trees, risk (percent stop / target / trailing
stop) and percent-of-equity sizing. Anything not modelled here is rejected by
``extra="forbid"`` so specs never silently drop fields.
"""

from __future__ import annotations

import datetime as dt
from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field

IDENT = r"^[A-Za-z_][A-Za-z0-9_]{0,39}$"
PRICE_FIELDS = ("open", "high", "low", "close", "volume", "hl2", "hlc3", "ohlc4")
PriceField = Literal["open", "high", "low", "close", "volume", "hl2", "hlc3", "ohlc4"]


class _Strict(BaseModel):
    """Base model that rejects unknown fields."""

    model_config = ConfigDict(extra="forbid")


class ParamRef(_Strict):
    """Reference to a declared strategy parameter, e.g. ``{"param": "fast"}``."""

    param: str


# A scalar slot accepts a literal or a parameter reference.
Num = Union[int, float, ParamRef]


class ParameterDef(_Strict):
    """A tunable strategy parameter; drives GUI controls, validation and optimization."""

    type: Literal["int", "float", "bool", "choice"]
    default: Union[bool, int, float, str]
    min: float | None = None
    max: float | None = None
    step: float | None = None
    choices: list[str] | None = None
    label: str | None = None
    description: str | None = None
    optimize: bool = True


class Metadata(_Strict):
    """Human-facing strategy metadata."""

    name: str = Field(min_length=1, max_length=120)
    description: str | None = None
    tags: list[str] = Field(default_factory=list)
    preset_id: str | None = None


class DataSpec(_Strict):
    """Which bars the strategy decides on."""

    base_timeframe: Literal["1d"] = "1d"
    price_adjustment: Literal["total_return"] = "total_return"


class IndicatorNode(_Strict):
    """An instance of a catalog indicator with concrete or parameterised arguments."""

    id: str = Field(pattern=IDENT)
    fn: str
    inputs: dict[str, str] = Field(default_factory=dict)
    params: dict[str, Union[int, float, str, ParamRef]] = Field(default_factory=dict)


class IndOperand(_Strict):
    """An indicator output, optionally lagged by ``shift`` bars (never negative)."""

    ind: str
    output: str | None = None
    shift: int = Field(default=0, ge=0, le=5000)


class PriceOperand(_Strict):
    """A price field of the base bars, optionally lagged."""

    price: PriceField
    shift: int = Field(default=0, ge=0, le=5000)


class ConstOperand(_Strict):
    """A literal number."""

    const: float


class ParamOperand(_Strict):
    """A parameter value used as an operand."""

    param: str


Operand = Union[IndOperand, PriceOperand, ConstOperand, ParamOperand]


class CompareNode(_Strict):
    """Binary comparison or crossover between two operands."""

    id: str | None = None
    op: Literal["gt", "gte", "lt", "lte", "crosses_above", "crosses_below"]
    left: Operand
    right: Operand


class TrendNode(_Strict):
    """True when ``value`` is higher (rising) or lower (falling) than ``bars`` ago."""

    id: str | None = None
    op: Literal["rising", "falling"]
    value: Operand
    bars: Union[int, ParamRef] = 1


class AlwaysNode(_Strict):
    """Always true; used by buy-and-hold style entries."""

    id: str | None = None
    op: Literal["always"]


class AllNode(_Strict):
    """Logical AND of child conditions."""

    id: str | None = None
    all: list["Condition"] = Field(min_length=1)


class AnyNode(_Strict):
    """Logical OR of child conditions."""

    id: str | None = None
    any: list["Condition"] = Field(min_length=1)


class NotNode(_Strict):
    """Logical NOT of a child condition (JSON key ``not``)."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True, serialize_by_alias=True)

    id: str | None = None
    not_: "Condition" = Field(alias="not")


Condition = Annotated[Union[AllNode, AnyNode, NotNode, CompareNode, TrendNode, AlwaysNode], Field()]


class Rules(_Strict):
    """Entry and exit condition trees; ``null`` means the rule never fires."""

    long_entry: Condition | None = None
    long_exit: Condition | None = None
    short_entry: Condition | None = None
    short_exit: Condition | None = None


class PercentLevel(_Strict):
    """A distance from the entry price expressed as a fraction (0.05 = 5%)."""

    type: Literal["percent"] = "percent"
    value: Num


class RiskSpec(_Strict):
    """Protective orders; submitted as native engine orders, never simulated by us."""

    allow_short: bool = False
    stop_loss: PercentLevel | None = None
    take_profit: PercentLevel | None = None
    trailing_stop: PercentLevel | None = None


class SizingSpec(_Strict):
    """Position sizing; this version supports percent of equity in whole shares."""

    method: Literal["percent_equity"] = "percent_equity"
    value: Num = 0.95


class StrategySpec(_Strict):
    """The full declarative strategy: the contract between GUI, API and engine."""

    spec_version: Literal["1.0"] = "1.0"
    kind: Literal["strategy"] = "strategy"
    metadata: Metadata
    parameters: dict[str, ParameterDef] = Field(default_factory=dict)
    parameter_constraints: list[str] = Field(default_factory=list)
    data: DataSpec = Field(default_factory=DataSpec)
    indicators: list[IndicatorNode] = Field(default_factory=list)
    rules: Rules = Field(default_factory=Rules)
    risk: RiskSpec = Field(default_factory=RiskSpec)
    sizing: SizingSpec = Field(default_factory=SizingSpec)


class RunConfig(_Strict):
    """Where and how a strategy is tested; kept separate from the strategy itself."""

    symbol: str = Field(min_length=1, max_length=20)
    start: dt.date = dt.date(2010, 1, 1)
    end: dt.date | None = None
    initial_capital: float = Field(default=100_000, gt=0)
    commission_pct: float = Field(default=0.0005, ge=0, le=0.05)
    fill_timing: Literal["next_open", "on_close"] = "next_open"
    slippage_bps: float = Field(default=5.0, ge=0, le=500)
    spread_bps: float = Field(default=0.0, ge=0, le=1000)
    seed: int = 42


for _model in (AllNode, AnyNode, NotNode, Rules, StrategySpec):
    _model.model_rebuild()

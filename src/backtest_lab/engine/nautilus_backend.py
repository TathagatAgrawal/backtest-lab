"""NautilusTrader backend: the only module that imports ``nautilus_trader``.

The engine does all simulation: order matching, intrabar stop/target/trailing
fills, commissions, cash and position accounting. Our code here is limited to
glue (docs/DESIGN.md §5.7, G7/G8/G10/G11):

* build the instrument, venue, bars (``ts_init`` = bar close) and, for next-open
  execution, one opening quote per bar (``ts_init`` = session open),
* ``SpecStrategy`` reads the precompiled ``SignalPlan`` and submits native orders,
* ``BpsFillModel`` applies slippage + half-spread to market orders through the
  engine's documented fill-model hook,
* normalise the engine's reports into ``EngineResult`` and reconcile the books.

Execution model:

* Decisions use only bar N (rules are evaluated in ``on_bar(N)``, after N closed).
* ``fill_timing="next_open"`` (default): orders are submitted when bar N+1's
  opening quote arrives and fill at the open (plus slippage).
  ``"on_close"``: orders are submitted in ``on_bar(N)`` and fill at N's close.
* Stops, targets and trailing stops are reduce-only native orders placed after the
  entry fills and anchored to the fill price. They follow the engine's bar rules:
  an intrabar move fills at the trigger/limit price, a gap fills at the open. No
  extra slippage is applied to them (a documented, slightly optimistic choice).
* Intrabar ordering uses the engine's adaptive high/low heuristic.
"""

from __future__ import annotations

import math
import warnings
from decimal import Decimal

import numpy as np
import pandas as pd
import nautilus_trader
from nautilus_trader.backtest.engine import BacktestEngine, BacktestEngineConfig
from nautilus_trader.backtest.models import FillModel, MakerTakerFeeModel
from nautilus_trader.config import LoggingConfig, StrategyConfig
from nautilus_trader.model.book import OrderBook
from nautilus_trader.model.data import Bar, BarType, BookOrder, QuoteTick
from nautilus_trader.model.enums import AccountType, BookType, OmsType, OrderSide, OrderType, TrailingOffsetType
from nautilus_trader.model.events import OrderFilled
from nautilus_trader.model.identifiers import InstrumentId, Symbol, Venue
from nautilus_trader.model.instruments import Equity
from nautilus_trader.model.objects import Currency, Money, Price, Quantity
from nautilus_trader.trading.strategy import Strategy

from backtest_lab.compiler.compile import SignalPlan
from backtest_lab.data.bars import session_open_ts
from backtest_lab.engine.base import EngineResult
from backtest_lab.spec.models import RunConfig

VENUE = Venue("SIM")
REASON_BY_TYPE = {
    "STOP_MARKET": "stop_loss",
    "LIMIT": "take_profit",
    "TRAILING_STOP_MARKET": "trailing_stop",
}
BOOK_SIZE = 1_000_000_000


class BpsFillModel(FillModel):
    """Fill model that moves market-order fills by a fixed fraction against the order.

    Uses the engine's ``get_orderbook_for_fill_simulation`` hook: for MARKET orders it
    returns a one-level book at ``best_ask * (1 + frac)`` / ``best_bid * (1 - frac)``
    with ample size. Other order types return ``None`` so the engine's own stop and
    limit rules apply unchanged (verified: a synthetic book would otherwise fill
    intrabar stops at the bar extreme instead of the trigger).
    """

    def __init__(self, frac: float, seed: int):
        """Store the per-side cost fraction (slippage + half spread)."""
        super().__init__(prob_fill_on_limit=1.0, prob_slippage=0.0, random_seed=seed)
        self.frac = frac

    def get_orderbook_for_fill_simulation(self, instrument, order, best_bid, best_ask):
        """Return the shifted one-level book for market orders, else defer to the engine."""
        if order.order_type != OrderType.MARKET or best_bid is None or best_ask is None:
            return None
        book = OrderBook(instrument.id, BookType.L2_MBP)
        size = Quantity.from_int(BOOK_SIZE)
        book.add(BookOrder(OrderSide.SELL, instrument.make_price(best_ask.as_double() * (1 + self.frac)), size, 1), 0)
        book.add(BookOrder(OrderSide.BUY, instrument.make_price(best_bid.as_double() * (1 - self.frac)), size, 2), 0)
        return book


class SpecStrategyConfig(StrategyConfig, frozen=True):
    """Serializable configuration; the signal plan itself is attached after construction."""

    bar_type: str
    currency: str = "USD"
    next_open: bool = True
    cost_frac: float = 0.0  # slippage + half spread + commission, used to size within available cash


class SpecStrategy(Strategy):
    """Generic strategy that routes precompiled decisions into native orders.

    It never decides *how* an order fills; it only decides *what* to order and when
    to submit it (at the decision bar's close, or at the next bar's opening quote).
    """

    def __init__(self, config: SpecStrategyConfig):
        """Initialise state; ``attach`` must be called before the run."""
        super().__init__(config)
        self.bar_type = BarType.from_str(config.bar_type)
        self.iid = self.bar_type.instrument_id
        self.next_open = config.next_open
        self.cost_frac = config.cost_frac
        self.currency = Currency.from_str(config.currency)
        self.cursor = 0
        self.reasons: dict[str, str] = {}
        self.run_warnings: list[dict] = []
        self.pending: tuple[bool, OrderSide | None] | None = None  # decided at close, executed at next open
        self.reversal: tuple[OrderSide, float, int] | None = None  # entry to submit once the exit fills

    def attach(self, plan: SignalPlan, ts_init: np.ndarray) -> None:
        """Attach the compiled plan as plain arrays aligned with the bars."""
        s = plan.signals
        self.ts = ts_init
        self.long_entry = s["long_entry"].to_numpy()
        self.long_exit = s["long_exit"].to_numpy()
        self.short_entry = s["short_entry"].to_numpy()
        self.short_exit = s["short_exit"].to_numpy()
        self.plan = plan

    def on_start(self) -> None:
        """Look up the instrument and subscribe to bars (and opening quotes for next-open)."""
        self.instrument = self.cache.instrument(self.iid)
        self.subscribe_bars(self.bar_type)
        if self.next_open:
            self.subscribe_quote_ticks(self.iid)

    def _warn(self, code: str, message: str, ts: int) -> None:
        """Record a run warning shown in the report."""
        self.run_warnings.append({"code": code, "message": message, "ts": pd.Timestamp(ts, tz="UTC").isoformat()})

    def _net(self) -> float:
        """Current signed position quantity (long > 0, short < 0)."""
        return float(self.portfolio.net_position(self.iid))

    def _close(self, reason: str) -> None:
        """Cancel protective orders and close the open position with a market order."""
        self.cancel_all_orders(self.iid)
        net = self._net()
        if net == 0:
            return
        order = self.order_factory.market(
            instrument_id=self.iid,
            order_side=OrderSide.SELL if net > 0 else OrderSide.BUY,
            quantity=Quantity.from_int(int(abs(net))),
            reduce_only=True,
        )
        self.reasons[str(order.client_order_id)] = reason
        self.submit_order(order)

    def _enter(self, side: OrderSide, ref_price: float, ts: int) -> None:
        """Size (whole shares, net of expected costs) and submit an entry market order."""
        equity = self.portfolio.account(VENUE).balance_total(self.currency).as_double()
        qty = int(math.floor(equity * self.plan.size_pct / (ref_price * (1 + self.cost_frac))))
        if qty < 1:
            self._warn("W_SIZE_ZERO", f"Equity {equity:,.2f} too small to buy one share at {ref_price:,.2f}.", ts)
            return
        order = self.order_factory.market(instrument_id=self.iid, order_side=side, quantity=Quantity.from_int(qty))
        self.reasons[str(order.client_order_id)] = "entry"
        self.submit_order(order)

    def _decide(self, i: int) -> tuple[bool, OrderSide | None]:
        """Turn bar i's signals and the current position into (exit?, entry side)."""
        want_long = bool(self.long_entry[i] and not self.long_exit[i])
        want_short = bool(self.plan.allow_short and self.short_entry[i] and not self.short_exit[i])
        net = self._net()
        if net > 0 and (self.long_exit[i] or self.short_entry[i]):
            return True, OrderSide.SELL if want_short else None
        if net < 0 and (self.short_exit[i] or self.long_entry[i]):
            return True, OrderSide.BUY if want_long else None
        if net == 0:
            return False, OrderSide.BUY if want_long else OrderSide.SELL if want_short else None
        return False, None

    def _act(self, do_exit: bool, entry: OrderSide | None, ref_price: float, ts: int) -> None:
        """Execute a decision now: exit (queueing a reversal entry) or enter when flat."""
        if do_exit and self._net() != 0:
            self.reversal = (entry, ref_price, ts) if entry is not None else None
            self._close("signal")
        elif entry is not None and self._net() == 0:
            self._enter(entry, ref_price, ts)

    def on_bar(self, bar: Bar) -> None:
        """Decide using bar N only; execute now (on_close) or at the next open (next_open)."""
        i = self.cursor
        self.cursor += 1
        if i >= len(self.ts) or int(self.ts[i]) != bar.ts_init:
            raise RuntimeError(f"SignalPlan misaligned with engine bars at index {i} (ts_init={bar.ts_init}).")
        if i == len(self.ts) - 1:
            self.pending = None
            self._close("end_of_test")
            return
        do_exit, entry = self._decide(i)
        if not do_exit and entry is None:
            self.pending = None
        elif self.next_open:
            self.pending = (do_exit, entry)
        else:
            self._act(do_exit, entry, bar.close.as_double(), bar.ts_init)

    def on_quote_tick(self, tick: QuoteTick) -> None:
        """At the next bar's opening quote, execute the decision taken at the previous close."""
        if self.pending is None:
            return
        do_exit, entry = self.pending
        self.pending = None
        # A protective stop may already have closed the position on this open's gap.
        if do_exit and self._net() == 0:
            do_exit = False
        open_price = tick.ask_price.as_double()
        self._act(do_exit, entry, open_price, tick.ts_init)

    def on_order_filled(self, event: OrderFilled) -> None:
        """After an entry fills, place reduce-only protective orders anchored to the fill price."""
        if self.reasons.get(str(event.client_order_id)) != "entry":
            return
        px = event.last_px.as_double()
        long = event.order_side == OrderSide.BUY
        exit_side = OrderSide.SELL if long else OrderSide.BUY
        qty = Quantity.from_int(int(abs(self._net())))
        sign = 1 if long else -1
        plan = self.plan
        if plan.stop_loss is not None:
            o = self.order_factory.stop_market(
                instrument_id=self.iid, order_side=exit_side, quantity=qty, reduce_only=True,
                trigger_price=self.instrument.make_price(px * (1 - sign * plan.stop_loss)),
            )
            self.reasons[str(o.client_order_id)] = "stop_loss"
            self.submit_order(o)
        if plan.take_profit is not None:
            o = self.order_factory.limit(
                instrument_id=self.iid, order_side=exit_side, quantity=qty, reduce_only=True,
                price=self.instrument.make_price(px * (1 + sign * plan.take_profit)),
            )
            self.reasons[str(o.client_order_id)] = "take_profit"
            self.submit_order(o)
        if plan.trailing_stop is not None:
            o = self.order_factory.trailing_stop_market(
                instrument_id=self.iid, order_side=exit_side, quantity=qty, reduce_only=True,
                trailing_offset=Decimal(str(round(plan.trailing_stop * 10_000, 4))),
                trailing_offset_type=TrailingOffsetType.BASIS_POINTS,
                trigger_price=self.instrument.make_price(px * (1 - sign * plan.trailing_stop)),
            )
            self.reasons[str(o.client_order_id)] = "trailing_stop"
            self.submit_order(o)

    def on_position_closed(self, event) -> None:
        """Cancel remaining protective orders once flat, then submit any queued reversal entry."""
        self.cancel_all_orders(self.iid)
        if self.reversal is not None and self._net() == 0:
            side, ref_price, ts = self.reversal
            self.reversal = None
            self._enter(side, ref_price, ts)

    def on_order_rejected(self, event) -> None:
        """Record rejected orders (e.g. insufficient cash)."""
        self._warn("W_ORDER_REJECTED", f"Order rejected: {event.reason}", event.ts_event)

    def on_order_denied(self, event) -> None:
        """Record orders denied by the risk engine."""
        self._warn("W_ORDER_DENIED", f"Order denied: {event.reason}", event.ts_event)


def _money(value) -> float:
    """Parse a Money, a list of Money, or their string forms (e.g. '[47.45 USD]') into a float."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return 0.0
    if isinstance(value, (list, tuple)):
        return sum(_money(v) for v in value)
    if hasattr(value, "as_double"):
        return value.as_double()
    text = str(value).strip("[]").strip()
    if not text:
        return 0.0
    return sum(float(part.split()[0]) for part in text.split(","))


def _to_bars(bars: pd.DataFrame, bar_type: BarType, inst: Equity) -> list[Bar]:
    """Convert close-timestamped OHLCV rows to engine bars with ts_event = ts_init = bar close.

    Built directly (not via BarDataWrangler) because pandas copy-on-write hands the
    wrangler read-only buffers; timestamps are taken verbatim from our index.
    """
    o, h, l, c, v = (bars[k].to_numpy(dtype="float64") for k in ("open", "high", "low", "close", "volume"))
    ts = bars.index.asi8
    make_price, make_qty = inst.make_price, inst.make_qty
    out = []
    for i in range(len(bars)):
        out.append(
            Bar(bar_type, make_price(o[i]), make_price(h[i]), make_price(l[i]), make_price(c[i]),
                make_qty(max(v[i], 1.0)), int(ts[i]), int(ts[i]))
        )
    return out


def _instrument(symbol: str, commission_pct: float, currency: Currency) -> Equity:
    """Build an equity instrument with whole-share lots and percentage commissions, priced in ``currency``."""
    fee = Decimal(str(commission_pct))
    return Equity(
        instrument_id=InstrumentId(Symbol(symbol), VENUE),
        raw_symbol=Symbol(symbol),
        currency=currency,
        price_precision=4,
        price_increment=Price.from_str("0.0001"),
        lot_size=Quantity.from_int(1),
        ts_event=0,
        ts_init=0,
        maker_fee=fee,
        taker_fee=fee,
    )


def _open_quotes(bars: pd.DataFrame, symbol: str, inst: Equity) -> list[QuoteTick]:
    """One zero-spread quote per bar at its session open, priced at the bar's open."""
    opens = session_open_ts(bars.index, symbol).asi8
    o = bars["open"].to_numpy(dtype="float64")
    size = Quantity.from_int(BOOK_SIZE)
    return [QuoteTick(inst.id, inst.make_price(o[i]), inst.make_price(o[i]), size, size, int(opens[i]), int(opens[i]))
            for i in range(len(bars))]


def run_nautilus(symbol: str, bars: pd.DataFrame, plan: SignalPlan, run: RunConfig, currency: str = "USD") -> EngineResult:
    """Run one single-symbol backtest through NautilusTrader and normalise the results.

    The account is denominated in the instrument's own ``currency`` (e.g. INR for NSE
    listings), so no FX conversion is involved.
    """
    ccy = Currency.from_str(currency)
    bars = bars.loc[bars.index >= plan.first_tradable] if plan.first_tradable is not None else bars
    plan_signals = plan.signals.loc[bars.index]
    plan = SignalPlan(**{**plan.__dict__, "signals": plan_signals})
    initial_capital = run.initial_capital
    next_open = run.fill_timing == "next_open"
    slip_frac = (run.slippage_bps + run.spread_bps / 2) / 10_000
    inst = _instrument(symbol, run.commission_pct, ccy)
    bar_type = BarType.from_str(f"{inst.id}-1-DAY-LAST-EXTERNAL")
    nt_bars = _to_bars(bars, bar_type, inst)
    ts_init = np.array([b.ts_init for b in nt_bars], dtype="int64")
    if not np.array_equal(ts_init, bars.index.asi8):
        raise RuntimeError("Bar timestamps changed during conversion; refusing to run.")
    data = nt_bars + (_open_quotes(bars, symbol, inst) if next_open else [])

    engine = BacktestEngine(BacktestEngineConfig(logging=LoggingConfig(log_level="ERROR", bypass_logging=True)))
    try:
        engine.add_venue(
            venue=VENUE,
            oms_type=OmsType.NETTING,
            account_type=AccountType.MARGIN if plan.allow_short else AccountType.CASH,
            base_currency=ccy,
            starting_balances=[Money(initial_capital, ccy)],
            default_leverage=Decimal(1),
            fill_model=BpsFillModel(slip_frac, run.seed) if slip_frac > 0 else FillModel(random_seed=run.seed),
            fee_model=MakerTakerFeeModel(),
            bar_adaptive_high_low_ordering=True,
        )
        engine.add_instrument(inst)
        engine.add_data(data)
        strat = SpecStrategy(SpecStrategyConfig(bar_type=str(bar_type), currency=currency, next_open=next_open,
                                                cost_frac=slip_frac + run.commission_pct))
        strat.attach(plan, ts_init)
        engine.add_strategy(strat)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            engine.run()
        fills_rep = engine.trader.generate_order_fills_report()
        pos_rep = engine.trader.generate_positions_report()
        final_balance = engine.portfolio.account(VENUE).balance_total(ccy).as_double()
        try:
            stats = {k: float(v) for k, v in engine.portfolio.analyzer.get_performance_stats_pnls().items()
                     if v is not None and not (isinstance(v, float) and math.isnan(v))}
        except Exception:  # statistics are informational only
            stats = {}
        reasons = dict(strat.reasons)
        run_warnings = list(strat.run_warnings)
    finally:
        engine.dispose()

    fills = _normalise_fills(fills_rep, reasons)
    trades = _normalise_trades(pos_rep, fills, bars.index)
    equity = _equity_curve(bars, fills, initial_capital)
    final_equity = float(equity["equity"].iloc[-1]) if len(equity) else initial_capital
    tolerance = 0.01 * max(1, len(fills))
    if abs(final_equity - final_balance) > tolerance:
        raise RuntimeError(
            f"Accounting mismatch: reconstructed equity {final_equity:.2f} != engine balance {final_balance:.2f}."
        )
    return EngineResult(
        fills=fills,
        trades=trades,
        equity=equity,
        engine_stats=stats,
        engine="nautilus_trader",
        engine_version=nautilus_trader.__version__,
        warnings=run_warnings,
    )


def _normalise_fills(rep: pd.DataFrame, reasons: dict[str, str]) -> pd.DataFrame:
    """Convert the engine's order-fills report into one row per filled order."""
    cols = ["ts", "order_id", "side", "quantity", "price", "commission", "order_type", "reason"]
    if rep is None or rep.empty:
        return pd.DataFrame(columns=cols)
    rep = rep[rep["status"].astype(str) == "FILLED"]
    out = pd.DataFrame(
        {
            "ts": pd.to_datetime(rep["ts_last"], utc=True),
            "order_id": rep.index.astype(str),
            "side": rep["side"].astype(str),
            "quantity": rep["filled_qty"].astype(float),
            "price": rep["avg_px"].astype(float),
            "commission": [_money(c) for c in rep["commissions"]],
            "order_type": rep["type"].astype(str),
        }
    )
    out["reason"] = [reasons.get(oid, REASON_BY_TYPE.get(t, "signal")) for oid, t in zip(out["order_id"], out["order_type"])]
    return out.sort_values(["ts", "order_id"]).reset_index(drop=True)


def _utc(value) -> pd.Timestamp:
    """Coerce a timestamp to tz-aware UTC."""
    ts = pd.Timestamp(value)
    return ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")


def _normalise_trades(rep: pd.DataFrame, fills: pd.DataFrame, index: pd.DatetimeIndex) -> pd.DataFrame:
    """Convert the engine's positions report into one row per closed round trip."""
    cols = ["trade_id", "direction", "entry_time", "entry_price", "exit_time", "exit_price", "quantity",
            "gross_pnl", "commission", "net_pnl", "return_pct", "bars_held", "holding_days", "exit_reason"]
    if rep is None or rep.empty:
        return pd.DataFrame(columns=cols)
    rep = rep[rep["ts_closed"].notna()].drop_duplicates(subset=["opening_order_id"]).sort_values("ts_opened")
    reason_by_order = dict(zip(fills["order_id"], fills["reason"]))
    rows = []
    for n, (_, r) in enumerate(rep.iterrows(), start=1):
        qty = float(r["peak_qty"])
        entry_px, exit_px = float(r["avg_px_open"]), float(r["avg_px_close"])
        direction = "long" if str(r["entry"]) == "BUY" else "short"
        sign = 1 if direction == "long" else -1
        gross = sign * (exit_px - entry_px) * qty
        net = _money(r["realized_pnl"])
        entry_t, exit_t = _utc(r["ts_opened"]), _utc(r["ts_closed"])
        rows.append(
            {
                "trade_id": n,
                "direction": direction,
                "entry_time": entry_t,
                "entry_price": entry_px,
                "exit_time": exit_t,
                "exit_price": exit_px,
                "quantity": qty,
                "gross_pnl": gross,
                "commission": gross - net,
                "net_pnl": net,
                "return_pct": net / (entry_px * qty) if qty else 0.0,
                "bars_held": int(index.searchsorted(exit_t) - index.searchsorted(entry_t)),
                "holding_days": (exit_t - entry_t).total_seconds() / 86400,
                "exit_reason": reason_by_order.get(str(r["closing_order_id"]), "signal"),
            }
        )
    return pd.DataFrame(rows, columns=cols)


def _equity_curve(bars: pd.DataFrame, fills: pd.DataFrame, initial: float) -> pd.DataFrame:
    """Mark-to-market equity at each bar close, rebuilt from engine fills (cash + position x close)."""
    idx = bars.index
    signed_qty = np.where(fills["side"] == "BUY", 1.0, -1.0) * fills["quantity"].to_numpy(dtype=float)
    cash_flow = -signed_qty * fills["price"].to_numpy(dtype=float) - fills["commission"].to_numpy(dtype=float)
    qty_delta = np.zeros(len(idx))
    cash_delta = np.zeros(len(idx))
    if len(fills):
        loc = idx.searchsorted(pd.DatetimeIndex(fills["ts"]), side="left")
        if (loc >= len(idx)).any():
            raise RuntimeError("A fill occurred after the last bar.")
        np.add.at(qty_delta, loc, signed_qty)
        np.add.at(cash_delta, loc, cash_flow)
    pos = np.cumsum(qty_delta)
    cash = float(initial) + np.cumsum(cash_delta)
    close = bars["close"].to_numpy(dtype=float)
    equity = cash + pos * close
    return pd.DataFrame(
        {"equity": equity, "cash": cash, "position_qty": pos, "exposure": pos * close / equity},
        index=idx.rename("ts"),
    )

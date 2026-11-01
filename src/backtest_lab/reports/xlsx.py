"""Excel report (XlsxWriter): summary, trade log, monthly returns, metrics, equity, assumptions.

Built only from the run record and its stored CSV files, never by re-running the
backtest, so the workbook always matches the run. All user-supplied text is written
with ``write_string`` and the workbook disables automatic formula/URL conversion, so
names like ``=HYPERLINK(...)`` stay inert (docs/DESIGN.md §11.5, §13).
"""

from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import pandas as pd
import xlsxwriter

from backtest_lab.data.bars import market_for
from backtest_lab.metrics import METRIC_INFO

DISCLAIMER = ("Research tool only. Backtested results are hypothetical, rely on historical data and simplified "
              "execution assumptions, and are not financial advice. Market data: Yahoo Finance (personal use only).")
EXCEL_MAX_ROWS = 1_000_000
TRADE_COLUMNS = [
    ("trade_id", "#", "int"), ("direction", "Side", "text"), ("entry_time", "Entry time", "datetime"),
    ("entry_price", "Entry price", "price"), ("exit_time", "Exit time", "datetime"), ("exit_price", "Exit price", "price"),
    ("quantity", "Quantity", "int"), ("gross_pnl", "Gross P&L", "money"), ("commission", "Costs", "money"),
    ("net_pnl", "Net P&L", "money"), ("return_pct", "Return", "pct"), ("bars_held", "Bars held", "int"),
    ("holding_days", "Days held", "num"), ("exit_reason", "Exit reason", "text"),
]
TRADE_COMMENTS = {
    "Entry time": "Fill time of the entry, in the exchange's local time.",
    "Exit time": "Fill time of the exit, in the exchange's local time.",
    "Costs": "Commission paid on entry and exit (slippage is already in the fill prices).",
    "Net P&L": "Profit or loss after commissions, in the account currency.",
    "Return": "Net P&L divided by the entry value.",
    "Exit reason": "signal = exit rule; stop_loss / take_profit / trailing_stop = protective order; end_of_test = closed at the last bar.",
}


def _local(ts: pd.Series, tz: str) -> pd.Series:
    """Parse ISO UTC strings and convert to naive local time (Excel has no time zones)."""
    return pd.to_datetime(ts, utc=True).dt.tz_convert(tz).dt.tz_localize(None)


def build_workbook(run: dict, folder: Path) -> bytes:
    """Build the .xlsx for a succeeded run and return its bytes."""
    trades = pd.read_csv(folder / run["files"]["trades"])
    equity = pd.read_csv(folder / run["files"]["equity"])
    currency = run.get("currency") or "USD"
    market = market_for(run["symbol"])
    tz = market.tz if market else "UTC"
    metrics, bench = run.get("metrics") or {}, run.get("benchmark_metrics") or {}
    manifest = run.get("manifest") or {}
    sym = manifest.get("symbol") or {}

    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True, "strings_to_formulas": False, "strings_to_urls": False,
                                   "strings_to_numbers": False})
    f = {
        "title": wb.add_format({"bold": True, "font_size": 16}),
        "sub": wb.add_format({"font_color": "#64748B"}),
        "h": wb.add_format({"bold": True, "bg_color": "#0F172A", "font_color": "#FFFFFF", "border": 1}),
        "label": wb.add_format({"bold": True}),
        "wrap": wb.add_format({"text_wrap": True, "valign": "top"}),
        "pct": wb.add_format({"num_format": "0.00%"}),
        "num": wb.add_format({"num_format": "0.00"}),
        "int": wb.add_format({"num_format": "#,##0"}),
        "price": wb.add_format({"num_format": "#,##0.0000"}),
        "money": wb.add_format({"num_format": f'#,##0.00 "{currency}"'}),
        "datetime": wb.add_format({"num_format": "yyyy-mm-dd hh:mm"}),
        "date": wb.add_format({"num_format": "yyyy-mm-dd"}),
        "pos": wb.add_format({"font_color": "#15803D"}),
        "neg": wb.add_format({"font_color": "#B91C1C"}),
        "warn": wb.add_format({"font_color": "#92400E", "text_wrap": True}),
        "small": wb.add_format({"font_color": "#64748B", "italic": True, "text_wrap": True}),
    }
    fmt_for = {"pct": f["pct"], "num": f["num"], "int": f["int"], "money": f["money"]}

    # Summary ------------------------------------------------------------------------------------
    ws = wb.add_worksheet("Summary")
    ws.set_column("A:A", 30)
    ws.set_column("B:C", 18)
    ws.set_column("E:E", 2)
    ws.write_string(0, 0, f"{run['strategy_name']}" + (f" v{run['version']}" if run.get("version") else ""), f["title"])
    data = manifest.get("data") or {}
    period = f"{str(data.get('first_bar', run['start']))[:10]} to {str(data.get('last_bar', run.get('end') or ''))[:10]}"
    ws.write_string(1, 0, f"{run['symbol']} · {sym.get('name') or ''} · {sym.get('exchange') or ''} · daily bars · {period}", f["sub"])
    ws.write_string(2, 0, f"Run {run['id']} · currency {currency}", f["sub"])
    ws.write_string(4, 0, "Metric", f["h"])
    ws.write_string(4, 1, "Strategy", f["h"])
    ws.write_string(4, 2, "Buy & hold", f["h"])
    kpis = ["total_return", "cagr", "sharpe", "sortino", "max_drawdown", "max_drawdown_days", "calmar",
            "volatility_ann", "trades", "win_rate", "profit_factor", "expectancy", "exposure", "final_equity"]
    r = 5
    for k in kpis:
        info = METRIC_INFO.get(k, {"label": k, "fmt": "num"})
        ws.write_string(r, 0, info["label"].replace("($)", f"({currency})").replace(" ($/trade)", f" ({currency}/trade)"))
        for col, src in ((1, metrics), (2, bench)):
            v = src.get(k)
            if v is not None and np.isfinite(v):
                ws.write_number(r, col, float(v), fmt_for.get(info["fmt"], f["num"]))
        r += 1
    r += 1
    warns = run.get("warnings") or []
    if warns:
        ws.write_string(r, 0, "Warnings", f["label"])
        for w in warns:
            r += 1
            ws.merge_range(r, 0, r, 2, f"⚠ {w.get('message', '')}", f["warn"])
        r += 2
    ws.write_string(r, 0, "Key assumptions", f["label"])
    for key in ("fill_timing", "slippage", "commission", "stops_and_targets", "data"):
        text = (manifest.get("assumptions") or {}).get(key)
        if text:
            r += 1
            ws.set_row(r, 32)
            ws.write_string(r, 0, key.replace("_", " "))
            ws.merge_range(r, 1, r, 2, text, f["wrap"])
    r += 2
    ws.set_row(r, 45)
    ws.merge_range(r, 0, r, 2, DISCLAIMER, f["small"])

    # Equity (data for the chart) -------------------------------------------------------------------
    eq = equity.copy()
    eq["date"] = _local(eq["timestamp"], tz).dt.normalize()
    eq = eq.groupby("date", as_index=False).last()  # one row per day (intraday-safe)
    if len(eq) > EXCEL_MAX_ROWS:
        eq = eq.iloc[-EXCEL_MAX_ROWS:]
    we = wb.add_worksheet("Equity")
    cols = [("date", "Date", f["date"]), ("equity", "Equity", f["money"]), ("benchmark_equity", "Buy & hold", f["money"]),
            ("drawdown_pct", "Drawdown", f["pct"]), ("cash", "Cash", f["money"]), ("position_qty", "Position", f["int"])]
    for c, (_, title, fmt) in enumerate(cols):
        we.write_string(0, c, title, f["h"])
        we.set_column(c, c, 16, fmt)
    for i, row in enumerate(eq.itertuples(index=False), start=1):
        for c, (key, _, fmt) in enumerate(cols):
            v = getattr(row, key)
            if key == "date":
                we.write_datetime(i, c, v.to_pydatetime(), fmt)
            elif v is not None and np.isfinite(v):
                we.write_number(i, c, float(v), fmt)
    we.freeze_panes(1, 1)
    n = len(eq)
    chart = wb.add_chart({"type": "line"})
    chart.add_series({"name": "Strategy", "categories": ["Equity", 1, 0, n, 0], "values": ["Equity", 1, 1, n, 1],
                      "line": {"color": "#2563EB", "width": 1.5}})
    chart.add_series({"name": "Buy & hold", "categories": ["Equity", 1, 0, n, 0], "values": ["Equity", 1, 2, n, 2],
                      "line": {"color": "#94A3B8", "width": 1.25, "dash_type": "dash"}})
    chart.set_title({"name": "Equity vs buy & hold"})
    chart.set_x_axis({"date_axis": True, "num_format": "yyyy"})
    chart.set_y_axis({"num_format": "#,##0", "major_gridlines": {"visible": True, "line": {"color": "#E2E8F0"}}})
    chart.set_legend({"position": "bottom"})
    chart.set_size({"width": 720, "height": 330})
    ws.insert_chart("F2", chart)
    dd = wb.add_chart({"type": "area"})
    dd.add_series({"name": "Drawdown", "categories": ["Equity", 1, 0, n, 0], "values": ["Equity", 1, 3, n, 3],
                   "fill": {"color": "#FCA5A5"}, "line": {"color": "#DC2626", "width": 0.75}})
    dd.set_title({"name": "Drawdown"})
    dd.set_x_axis({"date_axis": True, "num_format": "yyyy"})
    dd.set_y_axis({"num_format": "0%"})
    dd.set_legend({"none": True})
    dd.set_size({"width": 720, "height": 220})
    ws.insert_chart("F20", dd)

    # Trade log ---------------------------------------------------------------------------------------
    wt = wb.add_worksheet("Trade Log")
    tr = trades.copy()
    for c in ("entry_time", "exit_time"):
        if len(tr):
            tr[c] = _local(tr[c], tz)
    widths = {"text": 13, "datetime": 17, "price": 13, "money": 16, "pct": 10, "int": 10, "num": 10}
    fmts = {"text": None, "datetime": f["datetime"], "price": f["price"], "money": f["money"], "pct": f["pct"],
            "int": f["int"], "num": f["num"]}
    headers = []
    for c, (_, title, kind) in enumerate(TRADE_COLUMNS):
        label = f"{title} ({tz})" if kind == "datetime" else title
        headers.append({"header": label, "format": fmts[kind]} if fmts[kind] else {"header": label})
        wt.set_column(c, c, widths[kind] + (6 if kind == "datetime" else 0))
    rows = []
    for t in tr.itertuples(index=False):
        row = []
        for key, _, kind in TRADE_COLUMNS:
            v = getattr(t, key)
            if kind == "datetime":
                row.append(v.to_pydatetime())
            elif kind == "text":
                row.append(str(v))
            else:
                row.append(None if pd.isna(v) else float(v))
        rows.append(row)
    n_tr = len(rows)
    last_row = max(n_tr + 1, 2)
    totals = {
        "#": {"total_string": "Total"},
        "Net P&L": {"total_function": "sum"},
        "Gross P&L": {"total_function": "sum"},
        "Costs": {"total_function": "sum"},
        "Return": {"total_function": "average"},
        "Bars held": {"total_function": "average"},
    }
    for h in headers:
        base = h["header"].split(" (")[0]
        if base in totals:
            h.update(totals[base])
    wt.add_table(0, 0, last_row, len(TRADE_COLUMNS) - 1, {
        "name": "Trades", "columns": headers, "data": rows or None, "total_row": True,
        "style": "Table Style Light 9", "autofilter": True,
    })
    for c, (_, title, _) in enumerate(TRADE_COLUMNS):
        if title in TRADE_COMMENTS:
            wt.write_comment(0, c, TRADE_COMMENTS[title], {"x_scale": 2, "y_scale": 1.2})
    wt.freeze_panes(1, 1)
    if n_tr:
        pnl_col = [k for k, _, _ in TRADE_COLUMNS].index("net_pnl")
        ret_col = [k for k, _, _ in TRADE_COLUMNS].index("return_pct")
        wt.conditional_format(1, pnl_col, n_tr, pnl_col, {"type": "cell", "criteria": ">", "value": 0, "format": f["pos"]})
        wt.conditional_format(1, pnl_col, n_tr, pnl_col, {"type": "cell", "criteria": "<", "value": 0, "format": f["neg"]})
        wt.conditional_format(1, ret_col, n_tr, ret_col, {"type": "data_bar", "bar_solid": True,
                                                          "bar_color": "#86EFAC", "bar_negative_color": "#FCA5A5"})

    # Monthly returns ---------------------------------------------------------------------------------
    wm = wb.add_worksheet("Monthly Returns")
    eqd = eq.set_index("date")["equity"]
    monthly = eqd.resample("ME").last().pct_change()
    if len(eqd):
        first_month = eqd.resample("ME").last().index[0]
        monthly.loc[first_month] = eqd.resample("ME").last().iloc[0] / eqd.iloc[0] - 1
    yearly = eqd.resample("YE").last().pct_change()
    if len(eqd):
        yearly.iloc[0] = eqd.resample("YE").last().iloc[0] / eqd.iloc[0] - 1
    months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    wm.write_string(0, 0, "Year", f["h"])
    for c, m in enumerate(months, start=1):
        wm.write_string(0, c, m, f["h"])
    wm.write_string(0, 13, "Year", f["h"])
    wm.set_column(0, 0, 8)
    wm.set_column(1, 13, 9, f["pct"])
    years = sorted({d.year for d in monthly.index})
    for r_i, y in enumerate(years, start=1):
        wm.write_number(r_i, 0, y)
        for d, v in monthly[monthly.index.year == y].items():
            if pd.notna(v):
                wm.write_number(r_i, d.month, float(v), f["pct"])
        yv = yearly[yearly.index.year == y]
        if len(yv) and pd.notna(yv.iloc[0]):
            wm.write_number(r_i, 13, float(yv.iloc[0]), f["pct"])
    if years:
        wm.conditional_format(1, 1, len(years), 12, {"type": "3_color_scale", "min_color": "#F87171",
                                                     "mid_type": "num", "mid_value": 0, "mid_color": "#FFFFFF",
                                                     "max_color": "#4ADE80"})
    wm.freeze_panes(1, 1)

    # Metrics --------------------------------------------------------------------------------------------
    wmet = wb.add_worksheet("Metrics")
    for c, title in enumerate(["Group", "Metric", "Strategy", "Buy & hold", "Source"]):
        wmet.write_string(0, c, title, f["h"])
    wmet.set_column(0, 0, 12)
    wmet.set_column(1, 1, 28)
    wmet.set_column(2, 3, 16)
    wmet.set_column(4, 4, 12)
    for r_i, (k, info) in enumerate(METRIC_INFO.items(), start=1):
        wmet.write_string(r_i, 0, info["group"])
        wmet.write_string(r_i, 1, info["label"].replace("$", currency))
        for col, src in ((2, metrics), (3, bench)):
            v = src.get(k)
            if v is not None and np.isfinite(v):
                wmet.write_number(r_i, col, float(v), fmt_for.get(info["fmt"], f["num"]))
        wmet.write_string(r_i, 4, info["source"])

    # Assumptions -----------------------------------------------------------------------------------------
    wa = wb.add_worksheet("Assumptions")
    wa.set_column(0, 0, 24)
    wa.set_column(1, 1, 110, f["wrap"])
    rows_a: list[tuple[str, str]] = []
    rc = run.get("run_config") or {}
    rows_a += [(f"run: {k}", str(v)) for k, v in rc.items()]
    rows_a += [(f"parameter: {k}", str(v)) for k, v in (run.get("params") or {}).items()]
    rows_a += [(f"assumption: {k.replace('_', ' ')}", v) for k, v in (manifest.get("assumptions") or {}).items()]
    rows_a += [("engine", f"{manifest.get('engine', '')} {manifest.get('engine_version', '')}"),
               ("app version", str(manifest.get("app_version", ""))), ("disclaimer", DISCLAIMER)]
    wa.write_string(0, 0, "Item", f["h"])
    wa.write_string(0, 1, "Value", f["h"])
    for r_i, (k, v) in enumerate(rows_a, start=1):
        wa.write_string(r_i, 0, k)
        wa.write_string(r_i, 1, v)

    wb.close()
    return buf.getvalue()

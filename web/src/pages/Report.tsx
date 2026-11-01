// Backtest report: KPIs, equity vs benchmark, drawdown, trades on the price chart, trade log, metrics, assumptions.
import { useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, type Catalog, type Run } from "../api";
import { DrawdownChart, EquityChart, PriceChart, type Bars, type Marker } from "../charts";
import { ErrorBox, fmt, fmtDate, money } from "../util";

interface TradeRow {
  trade_id: number;
  direction: "long" | "short";
  entry_time: string;
  entry_price: number;
  exit_time: string;
  exit_price: number;
  quantity: number;
  net_pnl: number;
  commission: number;
  return_pct: number;
  bars_held: number;
  exit_reason: string;
}

interface EquityRow {
  timestamp: string;
  equity: number;
  benchmark_equity: number;
  drawdown_pct: number;
}

const KPIS = ["total_return", "cagr", "sharpe", "max_drawdown", "trades", "win_rate", "profit_factor", "exposure"];
const secs = (iso: string) => Math.floor(Date.parse(iso) / 1000);

export default function Report() {
  const { id = "" } = useParams();
  const [run, setRun] = useState<Run | null>(null);
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [trades, setTrades] = useState<TradeRow[]>([]);
  const [equity, setEquity] = useState<EquityRow[]>([]);
  const [prices, setPrices] = useState<Bars | null>(null);
  const [error, setError] = useState<unknown>(null);

  const [cancelling, setCancelling] = useState(false);

  useEffect(() => {
    let alive = true;
    let timer: number | undefined;
    const load = async () => {
      const [r, c] = await Promise.all([api.run(id), catalog ? Promise.resolve(catalog) : api.catalog()]);
      if (!alive) return;
      setRun(r);
      setCatalog(c);
      if (r.status === "queued" || r.status === "running") {
        timer = window.setTimeout(() => load().catch(setError), 500); // poll until finished
        return;
      }
      if (r.status !== "succeeded") return;
      const [t, e, p] = await Promise.all([
        api.artifact<TradeRow[]>(id, "trades"),
        api.artifact<EquityRow[]>(id, "equity"),
        api.artifact<Bars>(id, "prices"),
      ]);
      if (!alive) return;
      setTrades(t);
      setEquity(e);
      setPrices(p);
    };
    load().catch(setError);
    return () => {
      alive = false;
      window.clearTimeout(timer);
    };
  }, [id]); // eslint-disable-line react-hooks/exhaustive-deps

  const cancel = async () => {
    setCancelling(true);
    try {
      setRun(await api.cancelRun(id));
    } catch (e) {
      setError(e);
    } finally {
      setCancelling(false);
    }
  };

  const eqTime = useMemo(() => equity.map((e) => secs(e.timestamp)), [equity]);
  const markers: Marker[] = useMemo(
    () =>
      trades.flatMap((t) => [
        { time: secs(t.entry_time), kind: t.direction === "long" ? "long_entry" : "short_entry", text: `#${t.trade_id}` },
        { time: secs(t.exit_time), kind: t.direction === "long" ? "long_exit" : "short_exit", text: t.exit_reason.replace("_", " ") },
      ] as Marker[]),
    [trades],
  );

  if (error) return <div className="page"><ErrorBox error={error} /></div>;
  if (!run || !catalog) return <div className="page">Loading…</div>;
  const info = catalog.metrics;
  const ccy = run.currency ?? run.manifest?.currency ?? "USD";
  const symName = run.symbol_name ?? run.manifest?.symbol?.name;
  const m = run.metrics ?? {};
  const b = run.benchmark_metrics ?? {};
  const groups = [...new Set(Object.values(info).map((i) => i.group))];

  return (
    <div className="page report">
      <div className="row-between">
        <div>
          <Link to="/runs" className="muted">
            History /
          </Link>
          <h1>
            {run.strategy_name}
            {run.version ? <span className="muted"> v{run.version}</span> : null} · {run.symbol}
            {symName && <span className="muted subtitle"> {symName}</span>}
          </h1>
          <div className="muted">
            {fmtDate(String(run.manifest?.data?.first_bar ?? run.start))} → {fmtDate(String(run.manifest?.data?.last_bar ?? run.end ?? ""))} · daily bars ·
            capital {money(run.run_config.initial_capital, ccy)} · commission {(run.run_config.commission_pct * 100).toFixed(3)}% ·
            {(run.run_config.fill_timing ?? "on_close") === "on_close" ? " close fills" : " next-open fills"} · slippage {run.run_config.slippage_bps ?? 0} bps
            {run.run_config.spread_bps ? ` + spread ${run.run_config.spread_bps} bps` : ""} ·
            run {run.id}
            {run.duration_ms ? ` · ${run.duration_ms} ms` : ""}
          </div>
        </div>
        <div className="row">
          {run.strategy_id && (
            <Link className="btn secondary" to={`/strategies/${run.strategy_id}`}>
              Open strategy
            </Link>
          )}
          {run.status === "succeeded" && run.files && (
            <>
              <a className="btn" href={api.xlsxUrl(run.id)}>
                Excel report
              </a>
              <a className="btn secondary" href={api.csvUrl(run.id, "trades")}>
                Trades CSV
              </a>
              <a className="btn secondary" href={api.csvUrl(run.id, "equity")}>
                Equity CSV
              </a>
            </>
          )}
        </div>
      </div>

      {(run.status === "queued" || run.status === "running") && (
        <section className="panel progress-panel">
          <div className="row-between">
            <div>
              <strong>{run.status === "queued" ? "Queued" : "Running"}</strong>
              <span className="muted"> · {run.progress_msg ?? ""}</span>
            </div>
            <button className="btn danger" disabled={cancelling} onClick={cancel}>
              {cancelling ? "Cancelling…" : "Cancel"}
            </button>
          </div>
          <div className="progress">
            <div className="progress-bar" style={{ width: `${Math.round((run.progress ?? 0) * 100)}%` }} />
          </div>
        </section>
      )}
      {run.status === "failed" && (
        <div className="error-box">
          <strong>The backtest failed.</strong> {run.error?.message}
          {run.error?.hint && <div className="hint">{run.error.hint}</div>}
        </div>
      )}
      {(run.status === "cancelled" || run.status === "interrupted") && (
        <div className="warn-box">
          This run was {run.status}. {run.progress_msg}
          {run.strategy_id && (
            <>
              {" "}
              <Link to={`/strategies/${run.strategy_id}`}>Open the strategy</Link> to run it again.
            </>
          )}
        </div>
      )}
      {(run.warnings ?? []).length > 0 && (
        <div className="warn-box">
          {(run.warnings ?? []).map((w, i) => (
            <div key={i}>
              ⚠ {w.message} {w.ts && <span className="muted">({w.ts.slice(0, 10)})</span>}
            </div>
          ))}
        </div>
      )}

      {run.status === "succeeded" && (
        <>
          <div className="kpis">
            {KPIS.map((k) => (
              <div className="kpi" key={k}>
                <div className="kpi-label">{info[k]?.label ?? k}</div>
                <div className={`kpi-value ${typeof m[k] === "number" && ["total_return", "cagr"].includes(k) ? ((m[k] as number) >= 0 ? "pos" : "neg") : ""}`}>
                  {fmt(m[k], info[k]?.fmt, ccy)}
                </div>
                {k in b && <div className="kpi-bench">Buy &amp; hold: {fmt(b[k], info[k]?.fmt, ccy)}</div>}
              </div>
            ))}
          </div>

          <section className="panel">
            <h3>Equity vs buy &amp; hold {run.symbol}</h3>
            {equity.length > 0 && (
              <EquityChart time={eqTime} equity={equity.map((e) => e.equity)} benchmark={equity.map((e) => e.benchmark_equity)} />
            )}
            <h4>Drawdown</h4>
            {equity.length > 0 && <DrawdownChart time={eqTime} drawdown={equity.map((e) => e.drawdown_pct)} />}
          </section>

          <section className="panel">
            <h3>Trades on price</h3>
            {prices && <PriceChart bars={prices} markers={markers} height={420} />}
          </section>

          <section className="panel">
            <div className="panel-head">
              <h3>Trade log ({trades.length})</h3>
              <span className="spacer" />
              <a className="btn small secondary" href={api.csvUrl(run.id, "trades")}>
                Download CSV
              </a>
            </div>
            <div className="table-scroll">
              <table className="table compact">
                <thead>
                  <tr>
                    <th>#</th>
                    <th>Side</th>
                    <th>Entry</th>
                    <th className="right">Entry px</th>
                    <th>Exit</th>
                    <th className="right">Exit px</th>
                    <th className="right">Qty</th>
                    <th className="right">Net PnL</th>
                    <th className="right">Return</th>
                    <th className="right">Bars</th>
                    <th>Exit reason</th>
                  </tr>
                </thead>
                <tbody>
                  {trades.map((t) => (
                    <tr key={t.trade_id}>
                      <td>{t.trade_id}</td>
                      <td>{t.direction}</td>
                      <td>{fmtDate(t.entry_time)}</td>
                      <td className="right">{t.entry_price.toFixed(2)}</td>
                      <td>{fmtDate(t.exit_time)}</td>
                      <td className="right">{t.exit_price.toFixed(2)}</td>
                      <td className="right">{t.quantity}</td>
                      <td className={`right ${t.net_pnl >= 0 ? "pos" : "neg"}`}>{fmt(t.net_pnl, "money", ccy)}</td>
                      <td className={`right ${t.return_pct >= 0 ? "pos" : "neg"}`}>{fmt(t.return_pct, "pct")}</td>
                      <td className="right">{t.bars_held}</td>
                      <td>{t.exit_reason.replace("_", " ")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <section className="panel">
            <h3>All metrics</h3>
            <div className="metric-groups">
              {groups.map((g) => (
                <table className="table compact" key={g}>
                  <thead>
                    <tr>
                      <th>{g}</th>
                      <th className="right">Strategy</th>
                      <th className="right">Buy &amp; hold</th>
                      <th>Source</th>
                    </tr>
                  </thead>
                  <tbody>
                    {Object.entries(info)
                      .filter(([, i]) => i.group === g)
                      .map(([k, i]) => (
                        <tr key={k}>
                          <td>{i.label.replace(" ($)", "").replace(" ($/trade)", " (per trade)")}</td>
                          <td className="right">{fmt(m[k], i.fmt, ccy)}</td>
                          <td className="right">{k in b ? fmt(b[k], i.fmt, ccy) : ""}</td>
                          <td className="muted small">{i.source}</td>
                        </tr>
                      ))}
                  </tbody>
                </table>
              ))}
            </div>
          </section>
        </>
      )}

      <section className="panel">
        <h3>Assumptions &amp; reproducibility</h3>
        <table className="table compact">
          <tbody>
            {Object.entries(run.manifest?.assumptions ?? {}).map(([k, v]) => (
              <tr key={k}>
                <td className="nowrap">{k.replace("_", " ")}</td>
                <td>{v}</td>
              </tr>
            ))}
            <tr>
              <td>engine version</td>
              <td>nautilus_trader {run.manifest?.engine_version}</td>
            </tr>
            <tr>
              <td>parameters</td>
              <td>
                <code>{JSON.stringify(run.params)}</code>
              </td>
            </tr>
          </tbody>
        </table>
      </section>
    </div>
  );
}

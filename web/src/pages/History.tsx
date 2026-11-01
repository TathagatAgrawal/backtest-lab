// History: every backtest run, filterable, linking to its report.
import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { api, type Optimization, type Run } from "../api";
import { ErrorBox, fmt, fmtDate } from "../util";

export default function History() {
  const [runs, setRuns] = useState<Run[]>([]);
  const [opts, setOpts] = useState<Optimization[]>([]);
  const [tab, setTab] = useState<"runs" | "opts">("runs");
  const [error, setError] = useState<unknown>(null);
  const [q, setQ] = useState("");

  useEffect(() => {
    api.runs().then(setRuns).catch(setError);
    api.optimizations().then(setOpts).catch(setError);
  }, []);

  const shown = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return needle
      ? runs.filter((r) => `${r.strategy_name} ${r.symbol} ${r.symbol_name ?? ""}`.toLowerCase().includes(needle))
      : runs;
  }, [runs, q]);

  return (
    <div className="page">
      <div className="row-between">
        <h1>History</h1>
        <input className="search" placeholder="Filter by strategy, symbol or company…" value={q} onChange={(e) => setQ(e.target.value)} />
      </div>
      <ErrorBox error={error} />
      <div className="tabs">
        <button className={tab === "runs" ? "active" : ""} onClick={() => setTab("runs")}>
          Backtests ({runs.length})
        </button>
        <button className={tab === "opts" ? "active" : ""} onClick={() => setTab("opts")}>
          Optimizations ({opts.length})
        </button>
      </div>
      {tab === "opts" ? (
        <table className="table">
          <thead>
            <tr>
              <th>When</th>
              <th>Strategy</th>
              <th>Symbol</th>
              <th>Method</th>
              <th>Validation</th>
              <th>Verdict</th>
              <th>Best parameters</th>
              <th className="right">OOS Sharpe</th>
            </tr>
          </thead>
          <tbody>
            {opts
              .filter((o) => !q.trim() || `${o.strategy_name} ${o.symbol} ${o.symbol_name ?? ""}`.toLowerCase().includes(q.trim().toLowerCase()))
              .map((o) => (
                <tr key={o.id}>
                  <td className="muted">{o.created_at.slice(0, 16).replace("T", " ")}</td>
                  <td>
                    <Link to={`/optimizations/${o.id}`}>
                      {o.strategy_name}
                      {o.version ? ` v${o.version}` : ""}
                    </Link>
                  </td>
                  <td>{o.symbol}</td>
                  <td>{o.config.method.toUpperCase()} · {o.config.objective}</td>
                  <td>{o.config.validation.mode.replace("_", "-")}</td>
                  <td>
                    {o.status === "succeeded" && o.summary?.badge ? (
                      <span className={`badge-dot ${o.summary.badge.level}`}>{o.summary.badge.level.replace("_", " ")}</span>
                    ) : (
                      o.status
                    )}
                  </td>
                  <td className="small">
                    {o.summary?.best_params ? Object.entries(o.summary.best_params).map(([k, v]) => `${k}=${v}`).join(", ") : "—"}
                  </td>
                  <td className="right">{fmt(o.summary?.oos?.sharpe)}</td>
                </tr>
              ))}
          </tbody>
        </table>
      ) : shown.length === 0 ? (
        <p className="muted">No runs yet.</p>
      ) : (
        <table className="table">
          <thead>
            <tr>
              <th>When</th>
              <th>Strategy</th>
              <th>Symbol</th>
              <th>Period</th>
              <th className="right">Total return</th>
              <th className="right">CAGR</th>
              <th className="right">Sharpe</th>
              <th className="right">Max DD</th>
              <th className="right">Trades</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((r) => (
              <tr key={r.id}>
                <td className="muted">{r.created_at.slice(0, 16).replace("T", " ")}</td>
                <td>
                  <Link to={`/runs/${r.id}`}>
                    {r.strategy_name}
                    {r.version ? ` v${r.version}` : ""}
                  </Link>
                </td>
                <td title={r.symbol_name ?? undefined}>
                  {r.symbol}
                  {r.symbol_name && <div className="muted small ellipsis">{r.symbol_name}</div>}
                </td>
                <td>
                  {fmtDate(r.start)} → {r.end ? fmtDate(r.end) : "latest"}
                </td>
                {r.status === "succeeded" ? (
                  <>
                    <td className="right">{fmt(r.metrics?.total_return, "pct")}</td>
                    <td className="right">{fmt(r.metrics?.cagr, "pct")}</td>
                    <td className="right">{fmt(r.metrics?.sharpe)}</td>
                    <td className="right">{fmt(r.metrics?.max_drawdown, "pct")}</td>
                    <td className="right">{fmt(r.metrics?.trades, "int")}</td>
                  </>
                ) : (
                  <td colSpan={5} className={r.status === "failed" ? "inline-error" : "muted"}>
                    {r.status === "failed" ? `Failed: ${r.error?.message ?? ""}` : `${r.status[0].toUpperCase()}${r.status.slice(1)}${r.status === "running" || r.status === "queued" ? "…" : ""}`}
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

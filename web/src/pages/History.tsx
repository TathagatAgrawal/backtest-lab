// History: every backtest run, filterable, linking to its report.
import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { api, type Run } from "../api";
import { ErrorBox, fmt, fmtDate } from "../util";

export default function History() {
  const [runs, setRuns] = useState<Run[]>([]);
  const [error, setError] = useState<unknown>(null);
  const [q, setQ] = useState("");

  useEffect(() => {
    api.runs().then(setRuns).catch(setError);
  }, []);

  const shown = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return needle ? runs.filter((r) => `${r.strategy_name} ${r.symbol}`.toLowerCase().includes(needle)) : runs;
  }, [runs, q]);

  return (
    <div className="page">
      <div className="row-between">
        <h1>History</h1>
        <input className="search" placeholder="Filter by strategy or symbol…" value={q} onChange={(e) => setQ(e.target.value)} />
      </div>
      <ErrorBox error={error} />
      {shown.length === 0 ? (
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
                <td>{r.symbol}</td>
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
                  <td colSpan={5} className="inline-error">
                    Failed: {r.error?.message}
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

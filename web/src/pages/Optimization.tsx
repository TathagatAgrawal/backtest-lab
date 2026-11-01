// Optimization results: progress, overfit badge, best parameters (IS vs OOS), OOS curve, ranked trials,
// heatmap, walk-forward folds, stability, and promotion of any parameter set into a new strategy version.
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, type BadgeLevel, type Catalog, type Metrics, type Optimization as Opt, type Trial } from "../api";
import { LineChart } from "../charts";
import { ErrorBox, fmt, fmtDate } from "../util";

const BADGE: Record<BadgeLevel, { label: string; cls: string }> = {
  likely_overfit: { label: "Likely overfit", cls: "badge-red" },
  caution: { label: "Caution", cls: "badge-amber" },
  looks_robust: { label: "Looks robust", cls: "badge-green" },
};
const COMPARE = ["sharpe", "cagr", "total_return", "max_drawdown", "profit_factor", "win_rate", "trades"];

/** Format a parameter value compactly. */
function pv(v: unknown): string {
  return typeof v === "number" ? (Number.isInteger(v) ? String(v) : v.toFixed(4).replace(/0+$/, "")) : String(v);
}

/** Order-independent key for a parameter set. */
function keyOf(p: Record<string, unknown>): string {
  return JSON.stringify(p, Object.keys(p).sort());
}

/** Green-to-red background for a value within [lo, hi]. */
function heat(v: number | null, lo: number, hi: number): string {
  if (v === null || !Number.isFinite(v) || hi <= lo) return "#f1f5f9";
  const t = Math.max(0, Math.min(1, (v - lo) / (hi - lo)));
  const r = Math.round(248 - t * (248 - 74));
  const g = Math.round(113 + t * (222 - 113));
  const b = Math.round(113 + t * (128 - 113));
  return `rgb(${r},${g},${b})`;
}

export default function Optimization() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const [opt, setOpt] = useState<Opt | null>(null);
  const [trials, setTrials] = useState<Trial[]>([]);
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [showAll, setShowAll] = useState(false);
  const [axes, setAxes] = useState<[string, string] | null>(null);
  const [fold, setFold] = useState(0);
  const [promoting, setPromoting] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    let timer: number | undefined;
    let tick = 0;
    const load = async () => {
      const o = await api.optimization(id);
      if (!alive) return;
      setOpt(o);
      const running = o.status === "queued" || o.status === "running";
      if (!running || tick % 3 === 0) setTrials(await api.trials(id));
      tick++;
      if (running) timer = window.setTimeout(() => load().catch(setError), 1000);
    };
    api.catalog().then(setCatalog).catch(setError);
    load().catch(setError);
    return () => {
      alive = false;
      window.clearTimeout(timer);
    };
  }, [id]);

  const s = opt?.summary ?? null;
  const objective = opt?.config.objective ?? "sharpe";
  const numericDims = (s?.dims ?? []).filter((d) => d.kind !== "choice").map((d) => d.name);
  const paramNames = useMemo(() => {
    const names = new Set<string>();
    trials.forEach((t) => Object.keys(t.params).forEach((k) => names.add(k)));
    return [...names];
  }, [trials]);
  const folds = useMemo(() => [...new Set(trials.filter((t) => t.segment === "is").map((t) => t.fold))].sort(), [trials]);
  const isTrials = useMemo(
    () =>
      trials
        .filter((t) => t.segment === "is" && t.fold === fold)
        .sort((a, b) => Number(b.feasible) - Number(a.feasible) || (b.objective ?? -Infinity) - (a.objective ?? -Infinity)),
    [trials, fold],
  );
  const robustByKey = useMemo(() => new Map((s?.top_robust ?? []).map((r) => [keyOf(r.params), r])), [s]);

  const [ax, ay] = axes ?? [numericDims[0], numericDims[1]];
  const heatmap = useMemo(() => {
    if (!ax || !ay) return null;
    const xs = [...new Set(isTrials.map((t) => Number(t.params[ax])))].sort((a, b) => a - b);
    const ys = [...new Set(isTrials.map((t) => Number(t.params[ay])))].sort((a, b) => a - b);
    if (xs.length < 2 || ys.length < 2 || xs.length * ys.length > 900) return null;
    const cell = new Map<string, number>();
    for (const t of isTrials) {
      if (!t.feasible || t.objective === null) continue;
      const k = `${t.params[ax]}|${t.params[ay]}`;
      cell.set(k, Math.max(cell.get(k) ?? -Infinity, t.objective));
    }
    const vals = [...cell.values()];
    return { xs, ys, cell, lo: Math.min(...vals), hi: Math.max(...vals) };
  }, [isTrials, ax, ay]);

  const cancel = async () => {
    try {
      setOpt(await api.cancelOptimization(id));
    } catch (e) {
      setError(e);
    }
  };

  const promote = async (params: Record<string, unknown>, label: string) => {
    setPromoting(label);
    try {
      const r = await api.promote(id, params);
      if (r.run) navigate(`/runs/${r.run.id}`);
      else if (opt?.strategy_id) navigate(`/strategies/${opt.strategy_id}`);
    } catch (e) {
      setError(e);
    } finally {
      setPromoting(null);
    }
  };

  if (!opt || !catalog) return <div className="page">{error ? <ErrorBox error={error} /> : "Loading…"}</div>;
  const info = catalog.metrics;
  const objLabel = catalog.objectives[objective] ?? objective;
  const objFmt = info[objective]?.fmt ?? "num";
  const running = opt.status === "queued" || opt.status === "running";
  const v = opt.config.validation;

  const metricRow = (k: string, a: Metrics | null | undefined, b: Metrics | null | undefined) => (
    <tr key={k}>
      <td>{info[k]?.label ?? k}</td>
      <td className="right">{fmt(a?.[k], info[k]?.fmt)}</td>
      <td className="right">{b ? fmt(b[k], info[k]?.fmt) : "—"}</td>
    </tr>
  );

  return (
    <div className="page">
      <Link to={opt.strategy_id ? `/strategies/${opt.strategy_id}` : "/runs"} className="muted">
        ← {opt.strategy_name}
        {opt.version ? ` v${opt.version}` : ""}
      </Link>
      <h1>
        Optimization · {opt.symbol} {opt.symbol_name && <span className="muted subtitle">{opt.symbol_name}</span>}
      </h1>
      <div className="muted">
        {opt.config.method.toUpperCase()} · maximize {objLabel} ·{" "}
        {v.mode === "walk_forward"
          ? `walk-forward ${v.folds} folds (${Math.round(v.oos_fraction * 100)}% tested, ${v.anchored ? "anchored" : "rolling"})`
          : v.mode === "holdout"
            ? `holdout ${Math.round(v.train_fraction * 100)}/${100 - Math.round(v.train_fraction * 100)}`
            : "no validation"}
        {opt.config.constraints.length > 0 &&
          ` · constraints: ${opt.config.constraints.map((c) => `${c.metric} ${c.op} ${pv(c.value)}`).join(", ")}`}
        {" "}· {opt.trials_done ?? 0} backtests{opt.duration_ms ? ` in ${(opt.duration_ms / 1000).toFixed(1)} s` : ""}
      </div>

      {running && (
        <section className="panel progress-panel">
          <div className="row-between">
            <div>
              <strong>{opt.status === "queued" ? "Queued" : "Running"}</strong>
              <span className="muted"> · {opt.progress_msg}</span>
            </div>
            <button className="btn danger" onClick={cancel}>
              Cancel
            </button>
          </div>
          <div className="progress">
            <div className="progress-bar" style={{ width: `${Math.round((opt.progress ?? 0) * 100)}%` }} />
          </div>
        </section>
      )}
      {opt.status === "failed" && (
        <div className="error-box">
          <strong>The optimization failed.</strong> {opt.error?.message}
        </div>
      )}
      {(opt.status === "cancelled" || opt.status === "interrupted") && (
        <div className="warn-box">This optimization was {opt.status}. Completed trials are shown below.</div>
      )}
      <ErrorBox error={error} />

      {s && (
        <div className="opt-summary">
          <section className={`panel badge-panel ${BADGE[s.badge.level].cls}`}>
            <div className="badge-title">{BADGE[s.badge.level].label}</div>
            <ul>
              {s.badge.rules.map((r, i) => (
                <li key={i} className={BADGE[r.level].cls}>
                  {r.text}
                </li>
              ))}
            </ul>
            <div className="badge-facts">
              {s.dsr != null && <span title="Deflated Sharpe ratio">DSR {s.dsr.toFixed(2)}</span>}
              {s.stability != null && <span title="Median neighbour objective / best">Stability {Math.round(s.stability * 100)}%</span>}
              {s.wfe != null && <span title="Out-of-sample CAGR / in-sample CAGR">WF efficiency {Math.round(s.wfe * 100)}%</span>}
              <span>
                {s.counts.feasible ?? 0}/{s.counts.trials} trials feasible
              </span>
            </div>
          </section>

          <section className="panel">
            <div className="panel-head">
              <h3>{v.mode === "walk_forward" ? "Recommended parameters (latest fold)" : "Best parameters"}</h3>
            </div>
            {s.best_params ? (
              <>
                <div className="param-chips">
                  {Object.entries(s.best_params).map(([k, val]) => (
                    <span key={k} className="chip">
                      {k} = <strong>{pv(val)}</strong>
                    </span>
                  ))}
                </div>
                <table className="table compact">
                  <thead>
                    <tr>
                      <th />
                      <th className="right">In-sample</th>
                      <th className="right">{v.mode === "walk_forward" ? "Out-of-sample (stitched)" : "Out-of-sample"}</th>
                    </tr>
                  </thead>
                  <tbody>{COMPARE.map((k) => metricRow(k, s.best_is, s.oos))}</tbody>
                </table>
                {opt.strategy_id && (
                  <button className="btn" disabled={promoting !== null} onClick={() => promote(s.best_params!, "best")}>
                    {promoting === "best" ? "Saving…" : "Save as new version & backtest"}
                  </button>
                )}
              </>
            ) : (
              <p className="muted">No feasible parameter set. Relax the constraints or widen the ranges.</p>
            )}
          </section>
        </div>
      )}

      {s?.oos_curve && s.oos_curve.length > 1 && (
        <section className="panel">
          <h3>{v.mode === "walk_forward" ? "Stitched out-of-sample equity" : "Out-of-sample equity"}</h3>
          <p className="muted small">
            Only data the parameters were not chosen on. This is the honest estimate of how the optimized strategy performs.
          </p>
          <LineChart points={s.oos_curve} title="Out-of-sample" />
        </section>
      )}

      {s && s.folds.length > 1 && (
        <section className="panel">
          <h3>Walk-forward folds</h3>
          <table className="table compact">
            <thead>
              <tr>
                <th>Fold</th>
                <th>Train</th>
                <th>Test</th>
                <th>Best parameters</th>
                <th className="right">IS Sharpe</th>
                <th className="right">OOS Sharpe</th>
                <th className="right">OOS return</th>
                <th className="right">OOS trades</th>
              </tr>
            </thead>
            <tbody>
              {s.folds.map((f) => (
                <tr key={f.fold}>
                  <td>{f.fold + 1}</td>
                  <td>
                    {fmtDate(f.is_start)} → {fmtDate(f.is_end)}
                  </td>
                  <td>
                    {fmtDate(f.oos_start)} → {fmtDate(f.oos_end)}
                  </td>
                  <td>{f.best_params ? Object.entries(f.best_params).map(([k, x]) => `${k}=${pv(x)}`).join(", ") : "none feasible"}</td>
                  <td className="right">{fmt(f.best_is?.sharpe)}</td>
                  <td className="right">{fmt(f.oos?.sharpe)}</td>
                  <td className={`right ${(f.oos?.total_return ?? 0) >= 0 ? "pos" : "neg"}`}>{fmt(f.oos?.total_return, "pct")}</td>
                  <td className="right">{fmt(f.oos?.trades, "int")}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="muted small">Parameters that change a lot between folds are a warning sign: the "best" values are not stable over time.</p>
        </section>
      )}

      {heatmap && (
        <section className="panel">
          <div className="panel-head">
            <h3>Heatmap · {objLabel}</h3>
            <span className="muted small">best value over other parameters · in-sample{folds.length > 1 ? ` · fold ${fold + 1}` : ""}</span>
            <span className="spacer" />
            {numericDims.length > 2 && (
              <>
                <select value={ax} onChange={(e) => setAxes([e.target.value, ay])}>
                  {numericDims.map((d) => (
                    <option key={d}>{d}</option>
                  ))}
                </select>
                <span className="muted">×</span>
                <select value={ay} onChange={(e) => setAxes([ax, e.target.value])}>
                  {numericDims.map((d) => (
                    <option key={d}>{d}</option>
                  ))}
                </select>
              </>
            )}
          </div>
          <div className="heatmap-wrap">
            <table className="heatmap">
              <thead>
                <tr>
                  <th className="corner">
                    {ay} ↓ / {ax} →
                  </th>
                  {heatmap.xs.map((x) => (
                    <th key={x}>{pv(x)}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {heatmap.ys.map((y) => (
                  <tr key={y}>
                    <th>{pv(y)}</th>
                    {heatmap.xs.map((x) => {
                      const val = heatmap.cell.get(`${x}|${y}`) ?? null;
                      return (
                        <td key={x} style={{ background: heat(val, heatmap.lo, heatmap.hi) }} title={val === null ? "infeasible / not tried" : String(val)}>
                          {val === null ? "" : fmt(val, objFmt)}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="muted small">A broad plateau of good values is more trustworthy than a single bright cell.</p>
        </section>
      )}

      {trials.length > 0 && (
        <section className="panel">
          <div className="panel-head">
            <h3>Trials ({isTrials.length})</h3>
            {folds.length > 1 && (
              <select value={fold} onChange={(e) => setFold(Number(e.target.value))}>
                {folds.map((f) => (
                  <option key={f} value={f}>
                    Fold {f + 1}
                  </option>
                ))}
              </select>
            )}
            <span className="muted small">in-sample, ranked by {objLabel}; infeasible trials last</span>
          </div>
          <div className="table-scroll">
            <table className="table compact">
              <thead>
                <tr>
                  <th>#</th>
                  {paramNames.map((p) => (
                    <th key={p}>{p}</th>
                  ))}
                  <th className="right">{objLabel}</th>
                  <th className="right" title="0.5 × objective + 0.5 × neighbours' median">Robust</th>
                  <th className="right">CAGR</th>
                  <th className="right">Max DD</th>
                  <th className="right">Trades</th>
                  <th>Note</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {(showAll ? isTrials : isTrials.slice(0, 30)).map((t, i) => {
                  const rob = robustByKey.get(keyOf(t.params));
                  return (
                    <tr key={t.id} className={t.feasible ? "" : "muted"}>
                      <td>{i + 1}</td>
                      {paramNames.map((p) => (
                        <td key={p}>{pv(t.params[p])}</td>
                      ))}
                      <td className="right">{fmt(t.objective, objFmt)}</td>
                      <td className="right">{rob?.robust_score != null ? fmt(rob.robust_score, objFmt) : ""}</td>
                      <td className="right">{fmt(t.metrics?.cagr, "pct")}</td>
                      <td className="right">{fmt(t.metrics?.max_drawdown, "pct")}</td>
                      <td className="right">{fmt(t.metrics?.trades, "int")}</td>
                      <td className="small">{t.reason ?? ""}</td>
                      <td className="right">
                        {t.feasible && opt.strategy_id && !running && (
                          <button className="btn tiny secondary" disabled={promoting !== null} onClick={() => promote(t.params, `t${t.id}`)}>
                            {promoting === `t${t.id}` ? "…" : "Use"}
                          </button>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          {isTrials.length > 30 && (
            <button className="btn small secondary" onClick={() => setShowAll(!showAll)}>
              {showAll ? "Show top 30" : `Show all ${isTrials.length}`}
            </button>
          )}
          <p className="muted small">
            "Use" saves that parameter set as a new strategy version and runs a full backtest over the whole period
            (including the out-of-sample part, so that report is partly in-sample).
          </p>
        </section>
      )}
    </div>
  );
}

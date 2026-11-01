// Optimization setup: data, search space, method, objective, constraints, validation.
import { useEffect, useMemo, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { api, type Catalog, type OptimizationConfig, type ParamRange, type RunConfig, type Strategy } from "../api";
import { SymbolCard, SymbolPicker } from "../components/SymbolPicker";
import { ErrorBox } from "../util";

const DEFAULT_RUN: RunConfig = {
  symbol: "SPY", start: "2010-01-01", end: "", initial_capital: 100000, commission_pct: 0.0005,
  fill_timing: "next_open", slippage_bps: 5, spread_bps: 0,
};
const SECONDS_PER_TRIAL = 0.15;

/** Number of values a parameter contributes to a grid. */
function gridCount(r: ParamRange, type: string, choices?: string[] | null): number {
  if (!r.include) return 1;
  if (type === "bool") return 2;
  if (type === "choice") return Math.max(1, choices?.length ?? 1);
  if (r.min == null || r.max == null || r.max < r.min) return 1;
  const step = r.step || (type === "int" ? 1 : 0);
  return step ? Math.floor((r.max - r.min) / step + 1e-9) + 1 : 10;
}

export default function OptimizeSetup() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const location = useLocation();
  const [strategy, setStrategy] = useState<Strategy | null>(null);
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [run, setRun] = useState<RunConfig>({ ...DEFAULT_RUN, ...((location.state as { run?: RunConfig } | null)?.run ?? {}) });
  const [cfg, setCfg] = useState<OptimizationConfig>({
    method: "tpe", n_trials: 100, objective: "sharpe", constraints: [{ metric: "trades", op: ">=", value: 5 }],
    space: {}, validation: { mode: "walk_forward", train_fraction: 0.7, folds: 4, oos_fraction: 0.4, anchored: true },
    top_k: 5,
  });
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    Promise.all([api.strategy(id), api.catalog()])
      .then(([s, c]) => {
        setStrategy(s);
        setCatalog(c);
        const space: Record<string, ParamRange> = {};
        for (const [name, p] of Object.entries(s.latest?.spec.parameters ?? {})) {
          space[name] = { include: p.optimize !== false, min: p.min ?? null, max: p.max ?? null, step: p.step ?? null };
        }
        setCfg((c0) => ({ ...c0, space }));
      })
      .catch(setError);
  }, [id]);

  const params = strategy?.latest?.spec.parameters ?? {};
  const grid = useMemo(
    () =>
      Object.entries(cfg.space).reduce(
        (n, [name, r]) => n * gridCount(r, params[name]?.type ?? "float", params[name]?.choices),
        1,
      ),
    [cfg.space, params],
  );
  const included = Object.values(cfg.space).filter((r) => r.include).length;
  const perFold = cfg.method === "grid" ? grid : cfg.n_trials;
  const folds = cfg.validation.mode === "walk_forward" ? cfg.validation.folds : 1;
  const totalRuns = perFold * folds + (cfg.validation.mode === "walk_forward" ? 0 : cfg.top_k * 2 * included);
  const tooBig = cfg.method === "grid" && grid > 5000;

  const setRange = (name: string, patch: Partial<ParamRange>) =>
    setCfg((c) => ({ ...c, space: { ...c.space, [name]: { ...c.space[name], ...patch } } }));
  const setVal = (patch: Partial<OptimizationConfig["validation"]>) =>
    setCfg((c) => ({ ...c, validation: { ...c.validation, ...patch } }));

  const start = async () => {
    setBusy(true);
    setError(null);
    try {
      const opt = await api.optimize({ strategy_id: id, config: cfg, run_config: { ...run, end: run.end || null } });
      navigate(`/optimizations/${opt.id}`);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };

  if (!strategy || !catalog) return <div className="page">{error ? <ErrorBox error={error} /> : "Loading…"}</div>;
  const pctMetric = (m: string) => catalog.metrics[m]?.fmt === "pct";

  return (
    <div className="page">
      <Link to={`/strategies/${id}`} className="muted">
        ← {strategy.name} v{strategy.latest_version}
      </Link>
      <h1>Optimize parameters</h1>
      <p className="lead">
        Every trial is a full backtest through the same engine. Validate out of sample to see whether the best parameters
        hold up on data they were not chosen on.
      </p>

      <div className="opt-grid">
        <section className="panel">
          <h3>Data and costs</h3>
          <div className="form-grid">
            <label className="span2">
              Symbol
              <SymbolPicker value={run.symbol} onChange={(symbol) => setRun({ ...run, symbol })} />
            </label>
            <div className="span2">
              <SymbolCard symbol={run.symbol} />
            </div>
            <label>
              Start
              <input type="date" value={run.start} onChange={(e) => setRun({ ...run, start: e.target.value })} />
            </label>
            <label>
              End <span className="muted">(blank = latest)</span>
              <input type="date" value={run.end ?? ""} onChange={(e) => setRun({ ...run, end: e.target.value })} />
            </label>
            <label>
              Commission (%)
              <input type="number" step="0.01" value={+(run.commission_pct * 100).toFixed(4)}
                onChange={(e) => setRun({ ...run, commission_pct: Number(e.target.value) / 100 })} />
            </label>
            <label>
              Slippage (bps)
              <input type="number" min={0} value={run.slippage_bps}
                onChange={(e) => setRun({ ...run, slippage_bps: Math.max(0, Number(e.target.value)) })} />
            </label>
            <label className="span2">
              Fills
              <select value={run.fill_timing} onChange={(e) => setRun({ ...run, fill_timing: e.target.value as RunConfig["fill_timing"] })}>
                <option value="next_open">Next bar's open (realistic)</option>
                <option value="on_close">Same bar's close (optimistic)</option>
              </select>
            </label>
          </div>
        </section>

        <section className="panel">
          <h3>Search space</h3>
          <table className="param-table">
            <thead>
              <tr>
                <th />
                <th>Parameter</th>
                <th>Min</th>
                <th>Max</th>
                <th>Step</th>
                <th>Values</th>
              </tr>
            </thead>
            <tbody>
              {Object.entries(cfg.space).map(([name, r]) => {
                const p = params[name];
                const numeric = p?.type === "int" || p?.type === "float";
                return (
                  <tr key={name} className={r.include ? "" : "muted"}>
                    <td>
                      <input type="checkbox" checked={r.include} onChange={(e) => setRange(name, { include: e.target.checked })} />
                    </td>
                    <td>
                      <code>{name}</code> <span className="muted small">{p?.label ?? ""}</span>
                    </td>
                    {numeric ? (
                      (["min", "max", "step"] as const).map((f) => (
                        <td key={f}>
                          <input type="number" step="any" style={{ width: 70 }} disabled={!r.include} value={r[f] ?? ""}
                            onChange={(e) => setRange(name, { [f]: e.target.value === "" ? null : Number(e.target.value) })} />
                        </td>
                      ))
                    ) : (
                      <td colSpan={3} className="muted small">{p?.type === "bool" ? "true / false" : (p?.choices ?? []).join(", ")}</td>
                    )}
                    <td>{r.include ? gridCount(r, p?.type ?? "float", p?.choices) : "—"}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {Object.keys(cfg.space).length === 0 && (
            <p className="inline-error">This strategy has no parameters. Link values to parameters with {"{x}"} in the builder first.</p>
          )}
          <p className="muted small">Ranges must stay within each parameter's declared bounds. Constraints such as fast &lt; slow are respected automatically.</p>
        </section>

        <section className="panel">
          <h3>Method and objective</h3>
          <div className="form-grid">
            <label className="span2">
              Method
              <select value={cfg.method} onChange={(e) => setCfg({ ...cfg, method: e.target.value as OptimizationConfig["method"] })}>
                <option value="tpe">Bayesian (TPE): smart search, recommended</option>
                <option value="random">Random search</option>
                <option value="grid">Grid: every combination ({grid.toLocaleString()})</option>
              </select>
            </label>
            {cfg.method !== "grid" && (
              <label>
                Trials {folds > 1 ? "per fold" : ""}
                <input type="number" min={1} max={5000} value={cfg.n_trials}
                  onChange={(e) => setCfg({ ...cfg, n_trials: Math.max(1, Math.min(5000, Number(e.target.value))) })} />
              </label>
            )}
            <label>
              Objective (maximize)
              <select value={cfg.objective} onChange={(e) => setCfg({ ...cfg, objective: e.target.value })}>
                {Object.entries(catalog.objectives).map(([k, label]) => (
                  <option key={k} value={k}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <h4>Constraints</h4>
          {cfg.constraints.map((c, i) => (
            <div className="row" key={i}>
              <select value={c.metric} onChange={(e) => setCfg({ ...cfg, constraints: cfg.constraints.map((x, j) => (j === i ? { ...x, metric: e.target.value } : x)) })}>
                {catalog.constraint_metrics.map((m) => (
                  <option key={m} value={m}>
                    {catalog.metrics[m]?.label ?? m}
                  </option>
                ))}
              </select>
              <select value={c.op} onChange={(e) => setCfg({ ...cfg, constraints: cfg.constraints.map((x, j) => (j === i ? { ...x, op: e.target.value as ">=" | "<=" } : x)) })}>
                <option value=">=">≥</option>
                <option value="<=">≤</option>
              </select>
              <input type="number" step="any" style={{ width: 90 }} value={pctMetric(c.metric) ? +(c.value * 100).toFixed(4) : c.value}
                onChange={(e) => setCfg({ ...cfg, constraints: cfg.constraints.map((x, j) => (j === i ? { ...x, value: Number(e.target.value) / (pctMetric(c.metric) ? 100 : 1) } : x)) })} />
              {pctMetric(c.metric) && <span className="muted">%</span>}
              <button className="btn tiny danger" onClick={() => setCfg({ ...cfg, constraints: cfg.constraints.filter((_, j) => j !== i) })}>
                ✕
              </button>
            </div>
          ))}
          <div className="row">
            <button className="btn tiny secondary" onClick={() => setCfg({ ...cfg, constraints: [...cfg.constraints, { metric: "max_drawdown", op: ">=", value: -0.25 }] })}>
              + Max drawdown limit
            </button>
            <button className="btn tiny secondary" onClick={() => setCfg({ ...cfg, constraints: [...cfg.constraints, { metric: "trades", op: ">=", value: 10 }] })}>
              + Minimum trades
            </button>
          </div>
          <p className="muted small">Max drawdown is negative: "≥ -25%" means drawdowns no deeper than 25%.</p>
        </section>

        <section className="panel">
          <h3>Validation and robustness</h3>
          <div className="radio-list">
            <label>
              <input type="radio" checked={cfg.validation.mode === "walk_forward"} onChange={() => setVal({ mode: "walk_forward" })} />
              <strong>Walk-forward</strong> (recommended): re-optimize on the past, test on the next unseen window, repeat.
            </label>
            {cfg.validation.mode === "walk_forward" && (
              <div className="form-grid indent">
                <label>
                  Folds
                  <input type="number" min={2} max={10} value={cfg.validation.folds} onChange={(e) => setVal({ folds: Number(e.target.value) })} />
                </label>
                <label>
                  Tested out of sample (%)
                  <input type="number" min={10} max={70} value={Math.round(cfg.validation.oos_fraction * 100)}
                    onChange={(e) => setVal({ oos_fraction: Number(e.target.value) / 100 })} />
                </label>
                <label className="check span2">
                  <input type="checkbox" checked={cfg.validation.anchored} onChange={(e) => setVal({ anchored: e.target.checked })} />
                  Anchored (training always starts at the beginning)
                </label>
              </div>
            )}
            <label>
              <input type="radio" checked={cfg.validation.mode === "holdout"} onChange={() => setVal({ mode: "holdout" })} />
              <strong>Holdout</strong>: optimize on the first part, test once on the rest.
            </label>
            {cfg.validation.mode === "holdout" && (
              <div className="form-grid indent">
                <label>
                  Training share (%)
                  <input type="number" min={30} max={90} value={Math.round(cfg.validation.train_fraction * 100)}
                    onChange={(e) => setVal({ train_fraction: Number(e.target.value) / 100 })} />
                </label>
              </div>
            )}
            <label>
              <input type="radio" checked={cfg.validation.mode === "none"} onChange={() => setVal({ mode: "none" })} />
              <strong>None</strong>: in-sample only (optimistic; for exploration).
            </label>
          </div>
          {cfg.validation.mode !== "walk_forward" && (
            <label className="field">
              Stability check for the best
              <input type="number" min={0} max={20} style={{ width: 50 }} value={cfg.top_k}
                onChange={(e) => setCfg({ ...cfg, top_k: Math.max(0, Math.min(20, Number(e.target.value))) })} />
              results (tests neighbouring values)
            </label>
          )}
        </section>
      </div>

      <section className="panel run-bar">
        <div>
          About <strong>{totalRuns.toLocaleString()}</strong> backtests · roughly{" "}
          {Math.max(1, Math.round((totalRuns * SECONDS_PER_TRIAL) / 60))} min
          {tooBig && <span className="inline-error"> · The grid exceeds 5,000 combinations: widen steps or use TPE.</span>}
        </div>
        <button className="btn" disabled={busy || tooBig || included === 0} onClick={start}>
          {busy ? "Starting…" : "Start optimization ▶"}
        </button>
      </section>
      <ErrorBox error={error} />
    </div>
  );
}

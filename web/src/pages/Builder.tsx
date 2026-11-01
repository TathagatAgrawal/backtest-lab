// Strategy builder: edit the spec visually or as JSON, validate live, preview signals, save versions, run backtests.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  api,
  ApiError,
  type Catalog,
  type FieldError,
  type Optimization,
  type PreviewResult,
  type Run,
  type RunConfig,
  type Strategy,
  type StrategySpec,
  type Version,
} from "../api";
import { IndicatorsPanel, ParametersPanel, RiskPanel } from "../builder/Panels";
import { RuleEditor } from "../builder/RuleEditor";
import { Ctx, indicatorDef } from "../builder/shared";
import { PriceChart, type Marker, type Overlay } from "../charts";
import { SymbolCard, SymbolPicker } from "../components/SymbolPicker";
import { ErrorBox, FieldErrors, fmt, fmtDate, Markdown } from "../util";

const DEFAULT_RUN: RunConfig = {
  symbol: "SPY",
  start: "2010-01-01",
  end: "",
  initial_capital: 100000,
  commission_pct: 0.0005,
  fill_timing: "next_open",
  slippage_bps: 5,
  spread_bps: 0,
};

/** Stable JSON for dirty-checking. */
const canon = (s: unknown) => JSON.stringify(s);

export default function Builder() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [strategy, setStrategy] = useState<Strategy | null>(null);
  const [versions, setVersions] = useState<Version[]>([]);
  const [spec, setSpec] = useState<StrategySpec | null>(null);
  const [saved, setSaved] = useState<string>("");
  const [errors, setErrors] = useState<FieldError[]>([]);
  const [validState, setValidState] = useState<"checking" | "valid" | "invalid">("checking");
  const [tab, setTab] = useState<"visual" | "json">("visual");
  const [jsonText, setJsonText] = useState("");
  const [jsonError, setJsonError] = useState<string | null>(null);
  const [tutorial, setTutorial] = useState<string | null>(null);
  const [showTutorial, setShowTutorial] = useState(true);
  const [run, setRun] = useState<RunConfig>(DEFAULT_RUN);
  const [preview, setPreview] = useState<PreviewResult | null>(null);
  const [busy, setBusy] = useState<"preview" | "run" | "save" | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [runs, setRuns] = useState<Run[]>([]);
  const [opts, setOpts] = useState<Optimization[]>([]);
  const validateTimer = useRef<number | undefined>(undefined);

  const load = useCallback(async () => {
    const [cat, s, vs, rs, os] = await Promise.all([api.catalog(), api.strategy(id), api.versions(id), api.runs(id),
      api.optimizations(id)]);
    setOpts(os);
    setCatalog(cat);
    setStrategy(s);
    setVersions(vs);
    setRuns(rs);
    setSpec(s.latest!.spec);
    setSaved(canon(s.latest!.spec));
    if (s.preset_id) api.preset(s.preset_id).then((p) => setTutorial(p.tutorial ?? null)).catch(() => undefined);
  }, [id]);

  useEffect(() => {
    load().catch(setError);
  }, [load]);

  // Debounced live validation of the draft.
  useEffect(() => {
    if (!spec) return;
    setValidState("checking");
    window.clearTimeout(validateTimer.current);
    validateTimer.current = window.setTimeout(() => {
      api
        .validate(spec)
        .then(() => {
          setErrors([]);
          setValidState("valid");
        })
        .catch((e) => {
          setErrors(e instanceof ApiError ? e.errors : []);
          setValidState("invalid");
        });
    }, 350);
  }, [spec]);

  useEffect(() => {
    if (tab === "json" && spec) setJsonText(JSON.stringify(spec, null, 2));
  }, [tab]); // eslint-disable-line react-hooks/exhaustive-deps

  const update = useCallback((fn: (draft: StrategySpec) => void) => {
    setSpec((prev) => {
      if (!prev) return prev;
      const draft = structuredClone(prev);
      fn(draft);
      return draft;
    });
  }, []);

  const dirty = spec !== null && canon(spec) !== saved;

  const save = async (note?: string): Promise<boolean> => {
    if (!spec) return false;
    setBusy("save");
    setError(null);
    try {
      await api.saveVersion(id, spec, note);
      await load();
      return true;
    } catch (e) {
      setError(e);
      return false;
    } finally {
      setBusy(null);
    }
  };

  const doPreview = async () => {
    if (!spec) return;
    setBusy("preview");
    setError(null);
    try {
      setPreview(await api.preview(spec, run.symbol, run.start, run.end || undefined));
    } catch (e) {
      setError(e);
    } finally {
      setBusy(null);
    }
  };

  const doRun = async () => {
    if (!spec) return;
    if (dirty && !(await save("Saved before backtest"))) return;
    setBusy("run");
    setError(null);
    try {
      const r = await api.backtest({ strategy_id: id, run_config: { ...run, end: run.end || null } });
      navigate(`/runs/${r.id}`);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(null);
    }
  };

  const overlays: Overlay[] = useMemo(() => {
    if (!preview || !spec || !catalog) return [];
    const out: Overlay[] = [];
    for (const n of spec.indicators ?? []) {
      const def = indicatorDef(catalog, n.fn);
      if (!def) continue;
      const src = n.inputs?.source ?? def.source_default ?? "close";
      const onPrice = def.overlay && !["volume"].includes(src);
      for (const o of def.outputs) {
        const key = def.outputs.length === 1 ? n.id : `${n.id}.${o}`;
        if (preview.indicators[key]) out.push({ name: key, values: preview.indicators[key], pane: onPrice ? 0 : 1 });
      }
    }
    return out;
  }, [preview, spec, catalog]);

  const markers: Marker[] = useMemo(() => {
    if (!preview) return [];
    return (Object.entries(preview.signals) as [Marker["kind"], number[]][]).flatMap(([kind, times]) =>
      times.map((t) => ({ time: t, kind })),
    );
  }, [preview]);

  if (error && !spec) return <div className="page"><ErrorBox error={error} /></div>;
  if (!spec || !catalog || !strategy) return <div className="page">Loading…</div>;

  const allowShort = Boolean(spec.risk?.allow_short);
  return (
    <Ctx.Provider value={{ spec, catalog, errors, update }}>
      <div className="page builder">
        <div className="builder-head">
          <div className="title-block">
            <Link to="/strategies" className="muted">
              My strategies /
            </Link>
            <input
              className="name-input"
              value={spec.metadata.name}
              onChange={(e) => update((d) => void (d.metadata.name = e.target.value))}
            />
            <select
              className="version-select"
              value=""
              onChange={(e) => {
                const v = versions.find((x) => x.id === e.target.value);
                if (v && (!dirty || confirm("Discard unsaved changes and load this version?"))) setSpec(v.spec);
              }}
            >
              <option value="">v{strategy.latest_version} (latest) ▾</option>
              {versions.map((v) => (
                <option key={v.id} value={v.id}>
                  v{v.version} · {fmtDate(v.created_at)} · {v.change_note ?? ""}
                </option>
              ))}
            </select>
          </div>
          <div className="actions">
            <span className={`status ${validState}`}>
              {validState === "checking" ? "Checking…" : validState === "valid" ? "✓ Valid" : `✕ ${errors.length} problem${errors.length === 1 ? "" : "s"}`}
            </span>
            {dirty && <span className="status dirty">● Unsaved</span>}
            <button
              className="btn secondary"
              disabled={!dirty || validState !== "valid" || busy !== null}
              onClick={() => save(prompt("Describe this change (optional):") ?? undefined)}
            >
              {busy === "save" ? "Saving…" : "Save version"}
            </button>
          </div>
        </div>
        <textarea
          className="description"
          rows={2}
          placeholder="Description"
          value={spec.metadata.description ?? ""}
          onChange={(e) => update((d) => void (d.metadata.description = e.target.value))}
        />

        <div className="builder-body">
          <div className="builder-main">
            <div className="tabs">
              <button className={tab === "visual" ? "active" : ""} onClick={() => setTab("visual")}>
                Visual
              </button>
              <button className={tab === "json" ? "active" : ""} onClick={() => setTab("json")}>
                JSON
              </button>
            </div>
            {tab === "visual" ? (
              <>
                <ParametersPanel />
                <IndicatorsPanel />
                <section className="panel">
                  <div className="panel-head">
                    <h3>Rules</h3>
                    <span className="muted">Evaluated at each bar's close. Orders fill at that close.</span>
                  </div>
                  <RuleEditor name="long_entry" title="Long entry" />
                  <RuleEditor name="long_exit" title="Long exit" />
                  <RuleEditor name="short_entry" title="Short entry" disabled={allowShort ? undefined : "Enable short selling in Risk & sizing to add short rules."} />
                  <RuleEditor name="short_exit" title="Short exit" disabled={allowShort ? undefined : "Enable short selling in Risk & sizing to add short rules."} />
                </section>
                <RiskPanel />
              </>
            ) : (
              <section className="panel">
                <p className="muted">
                  The exact spec the API accepts. Edit and apply; the visual editor updates too.
                </p>
                <textarea className="json-editor" value={jsonText} onChange={(e) => setJsonText(e.target.value)} spellCheck={false} />
                <div className="row">
                  <button
                    className="btn"
                    onClick={() => {
                      try {
                        const parsed = JSON.parse(jsonText);
                        if (!parsed || typeof parsed !== "object" || typeof parsed.metadata?.name !== "string") {
                          throw new Error("The spec must be a JSON object with metadata.name.");
                        }
                        setSpec(parsed);
                        setJsonError(null);
                      } catch (e) {
                        setJsonError(String(e));
                      }
                    }}
                  >
                    Apply JSON
                  </button>
                  {jsonError && <span className="inline-error">{jsonError}</span>}
                </div>
              </section>
            )}
            {errors.length > 0 && (
              <section className="panel problems">
                <h3>Problems</h3>
                <FieldErrors errors={errors} />
              </section>
            )}
          </div>

          <aside className="builder-side">
            {tutorial && (
              <section className="panel tutorial">
                <div className="panel-head">
                  <h3>Tutorial</h3>
                  <span className="spacer" />
                  <button className="btn tiny secondary" onClick={() => setShowTutorial(!showTutorial)}>
                    {showTutorial ? "Hide" : "Show"}
                  </button>
                </div>
                {showTutorial && <Markdown text={tutorial} />}
              </section>
            )}
            <section className="panel">
              <h3>Test it</h3>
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
                  Capital (account currency)
                  <input type="number" value={run.initial_capital} onChange={(e) => setRun({ ...run, initial_capital: Number(e.target.value) })} />
                </label>
                <label>
                  Commission (%)
                  <input
                    type="number"
                    step="0.01"
                    value={+(run.commission_pct * 100).toFixed(4)}
                    onChange={(e) => setRun({ ...run, commission_pct: Number(e.target.value) / 100 })}
                  />
                </label>
                <label title="Market-order cost added against you on every entry and signal exit.">
                  Slippage (bps)
                  <input type="number" min={0} step="1" value={run.slippage_bps}
                    onChange={(e) => setRun({ ...run, slippage_bps: Math.max(0, Number(e.target.value)) })} />
                </label>
                <label title="Bid-ask spread; half of it is paid on every market order.">
                  Spread (bps)
                  <input type="number" min={0} step="1" value={run.spread_bps}
                    onChange={(e) => setRun({ ...run, spread_bps: Math.max(0, Number(e.target.value)) })} />
                </label>
                <label className="span2" title="When orders decided at a bar's close are executed.">
                  Fills
                  <select value={run.fill_timing} onChange={(e) => setRun({ ...run, fill_timing: e.target.value as RunConfig["fill_timing"] })}>
                    <option value="next_open">Next bar's open (realistic)</option>
                    <option value="on_close">Same bar's close (optimistic)</option>
                  </select>
                </label>
              </div>
              <div className="row">
                <button className="btn secondary" disabled={validState !== "valid" || busy !== null} onClick={doPreview}>
                  {busy === "preview" ? "Loading…" : "Preview signals"}
                </button>
                <button className="btn" disabled={validState !== "valid" || busy !== null} onClick={doRun}>
                  {busy === "run" ? "Running backtest…" : "Run backtest ▶"}
                </button>
                <button
                  className="btn secondary"
                  disabled={validState !== "valid" || busy !== null}
                  title={Object.keys(spec.parameters ?? {}).length ? "Search for the best parameter values" : "Add parameters first (link values with {x})"}
                  onClick={async () => {
                    if (dirty && !(await save("Saved before optimization"))) return;
                    navigate(`/strategies/${id}/optimize`, { state: { run } });
                  }}
                >
                  Optimize ⚙
                </button>
              </div>
              <p className="muted small">
                Preview shows where your rules fire (no trades simulated). Run backtest saves the strategy if needed and
                simulates it with NautilusTrader in the background; the report shows progress and can cancel it. The
                first run of a symbol downloads its history. Indian stocks are simulated in INR.
              </p>
              <ErrorBox error={error} />
            </section>
            {opts.length > 0 && (
              <section className="panel">
                <h3>Optimizations</h3>
                <table className="table compact">
                  <tbody>
                    {opts.slice(0, 6).map((o) => (
                      <tr key={o.id}>
                        <td>
                          <Link to={`/optimizations/${o.id}`}>
                            v{o.version} · {o.symbol}
                          </Link>
                        </td>
                        <td>
                          {o.status === "succeeded" && o.summary?.badge ? (
                            <span className={`badge-dot ${o.summary.badge.level}`}>{o.summary.badge.level.replace("_", " ")}</span>
                          ) : (
                            o.status
                          )}
                        </td>
                        <td className="muted">{fmtDate(o.created_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </section>
            )}
            {runs.length > 0 && (
              <section className="panel">
                <h3>Recent runs</h3>
                <table className="table compact">
                  <tbody>
                    {runs.slice(0, 8).map((r) => (
                      <tr key={r.id}>
                        <td>
                          <Link to={`/runs/${r.id}`}>
                            v{r.version} · {r.symbol}
                          </Link>
                        </td>
                        <td>{r.status === "succeeded" ? fmt(r.metrics?.total_return, "pct") : r.status}</td>
                        <td>{fmt(r.metrics?.sharpe)}</td>
                        <td className="muted">{fmtDate(r.created_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </section>
            )}
          </aside>
        </div>

        {preview && (
          <section className="panel">
            <div className="panel-head">
              <h3>
                Signal preview · {preview.symbol}
              </h3>
              <span className="muted">
                ▲ long entry ({preview.signals.long_entry.length}) · ▼ long exit ({preview.signals.long_exit.length})
                {allowShort && ` · short entry (${preview.signals.short_entry.length}) · short exit (${preview.signals.short_exit.length})`}
                {" "}· warm-up {preview.warmup_bars} bars
              </span>
            </div>
            <PriceChart bars={preview.bars} overlays={overlays} markers={markers} height={460} />
            <p className="muted small">
              Markers show every bar where a rule is true. The backtest ignores entries while a position is open, so
              there are usually more markers than trades.
            </p>
          </section>
        )}
      </div>
    </Ctx.Provider>
  );
}

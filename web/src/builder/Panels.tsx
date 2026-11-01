// Builder panels: parameters, indicators, and risk & sizing.
import type { Condition, IndicatorNode, Operand, ParameterDef, StrategySpec } from "../api";
import { errorsAt } from "../util";
import { indicatorDef, NumOrParam, seriesOptions, useBuilder } from "./shared";

/** Rename an indicator id everywhere it is referenced (rules and indicator sources). */
function renameIndicator(spec: StrategySpec, from: string, to: string) {
  const fixOperand = (o: Operand) => {
    if ("ind" in o && o.ind === from) (o as { ind: string }).ind = to;
  };
  const walk = (n: Condition | null | undefined) => {
    if (!n) return;
    if ("all" in n) n.all.forEach(walk);
    else if ("any" in n) n.any.forEach(walk);
    else if ("not" in n) walk(n.not);
    else {
      if ("left" in n) fixOperand(n.left);
      if ("right" in n) fixOperand(n.right);
      if ("value" in n) fixOperand(n.value);
    }
  };
  Object.values(spec.rules ?? {}).forEach((r) => walk(r ?? null));
  for (const ind of spec.indicators ?? []) {
    const src = ind.inputs?.source;
    if (src && (src === from || src.startsWith(`${from}.`))) ind.inputs!.source = to + src.slice(from.length);
  }
}

/** Unique indicator id based on the function name. */
function newIndicatorId(spec: StrategySpec, fn: string): string {
  const taken = new Set((spec.indicators ?? []).map((i) => i.id));
  const base = fn.toLowerCase();
  if (!taken.has(base)) return base;
  let i = 2;
  while (taken.has(`${base}_${i}`)) i++;
  return `${base}_${i}`;
}

export function ParametersPanel() {
  const { spec, update, errors } = useBuilder();
  const params = Object.entries(spec.parameters ?? {});
  const setParam = (name: string, patch: Partial<ParameterDef>) =>
    update((d) => {
      d.parameters![name] = { ...d.parameters![name], ...patch };
    });
  const rename = (from: string, to: string) => {
    if (!to || to === from || spec.parameters?.[to]) return;
    update((d) => {
      const entries = Object.entries(d.parameters ?? {}).map(([k, v]) => [k === from ? to : k, v] as const);
      d.parameters = Object.fromEntries(entries);
      const json = JSON.stringify(d).replaceAll(`{"param":"${from}"}`, `{"param":"${to}"}`);
      Object.assign(d, JSON.parse(json));
      d.parameter_constraints = (d.parameter_constraints ?? []).map((c) => c.replace(new RegExp(`\\b${from}\\b`, "g"), to));
    });
  };
  return (
    <section className="panel">
      <div className="panel-head">
        <h3>Parameters</h3>
        <span className="muted">Tunable values. Link any number to a parameter with {"{x}"}.</span>
      </div>
      {params.length === 0 && <p className="muted">No parameters yet.</p>}
      {params.length > 0 && (
        <table className="param-table">
          <thead>
            <tr>
              <th>Name</th>
              <th>Type</th>
              <th>Value</th>
              <th>Min</th>
              <th>Max</th>
              <th>Step</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {params.map(([name, p]) => (
              <tr key={name} className={errorsAt(errors, ["parameters", name]).length ? "has-error" : ""}>
                <td>
                  <input defaultValue={name} style={{ width: 110 }} onBlur={(e) => rename(name, e.target.value.trim())} />
                </td>
                <td>
                  <select value={p.type} onChange={(e) => setParam(name, { type: e.target.value as ParameterDef["type"] })}>
                    <option value="int">int</option>
                    <option value="float">float</option>
                  </select>
                </td>
                {(["default", "min", "max", "step"] as const).map((f) => (
                  <td key={f}>
                    <input
                      type="number"
                      step="any"
                      style={{ width: 70 }}
                      value={p[f] === null || p[f] === undefined ? "" : Number(p[f])}
                      onChange={(e) => setParam(name, { [f]: e.target.value === "" ? null : Number(e.target.value) })}
                    />
                  </td>
                ))}
                <td>
                  <button
                    type="button"
                    className="btn tiny danger"
                    title="Delete parameter"
                    onClick={() =>
                      update((d) => {
                        delete d.parameters![name];
                      })
                    }
                  >
                    ✕
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <div className="constraints">
        <label>
          Constraints <span className="muted">(one per line, e.g. fast &lt; slow)</span>
        </label>
        <textarea
          rows={2}
          value={(spec.parameter_constraints ?? []).join("\n")}
          onChange={(e) =>
            update((d) => {
              d.parameter_constraints = e.target.value.split("\n").filter((l) => l.trim());
            })
          }
        />
      </div>
    </section>
  );
}

function IndicatorRow({ node, index }: { node: IndicatorNode; index: number }) {
  const { spec, catalog, update, errors } = useBuilder();
  const def = indicatorDef(catalog, node.fn);
  const myErrors = errorsAt(errors, ["indicators", index]);
  const set = (patch: Partial<IndicatorNode>) =>
    update((d) => {
      d.indicators![index] = { ...d.indicators![index], ...patch };
    });
  const categories = [...new Set(catalog.indicators.map((i) => i.category))];
  const sources = [
    ...catalog.price_fields.map((f) => ({ value: f, label: f })),
    ...seriesOptions(spec, catalog, index),
  ];
  return (
    <div className={`indicator ${myErrors.length ? "has-error" : ""}`}>
      <div className="indicator-row">
        <input
          className="ind-id"
          defaultValue={node.id}
          title="Indicator id (used in rules)"
          onBlur={(e) => {
            const to = e.target.value.trim();
            if (!to || to === node.id) return;
            update((d) => {
              renameIndicator(d, node.id, to);
              d.indicators![index].id = to;
            });
          }}
        />
        <span>=</span>
        <select
          value={node.fn}
          onChange={(e) => {
            const nd = indicatorDef(catalog, e.target.value)!;
            set({
              fn: nd.fn,
              params: Object.fromEntries(nd.params.map((p) => [p.name, p.default])),
              inputs: nd.inputs.includes("source") ? { source: nd.source_default ?? "close" } : {},
            });
          }}
        >
          {categories.map((c) => (
            <optgroup key={c} label={c}>
              {catalog.indicators
                .filter((i) => i.category === c)
                .map((i) => (
                  <option key={i.fn} value={i.fn}>
                    {i.fn} · {i.title}
                  </option>
                ))}
            </optgroup>
          ))}
        </select>
        {def?.inputs.includes("source") && (
          <label className="field">
            of
            <select value={node.inputs?.source ?? def.source_default ?? "close"} onChange={(e) => set({ inputs: { source: e.target.value } })}>
              {sources.map((s) => (
                <option key={s.value} value={s.value}>
                  {s.label}
                </option>
              ))}
            </select>
          </label>
        )}
        {def?.params.map((p) => (
          <label className="field" key={p.name} title={p.description}>
            {p.name}
            <NumOrParam
              value={node.params?.[p.name] ?? p.default}
              integer={p.type === "int"}
              min={p.min}
              max={p.max}
              suggestName={`${node.id}_${p.name}`}
              width={64}
              onChange={(v) => set({ params: { ...(node.params ?? {}), [p.name]: v } })}
            />
          </label>
        ))}
        <span className="spacer" />
        <button
          type="button"
          className="btn tiny danger"
          title="Remove indicator"
          onClick={() =>
            update((d) => {
              d.indicators!.splice(index, 1);
            })
          }
        >
          ✕
        </button>
      </div>
      {def && (
        <div className="muted small">
          {def.description} Outputs: {def.outputs.map((o) => (def.outputs.length > 1 ? `${node.id}.${o}` : node.id)).join(", ")}
        </div>
      )}
      {myErrors.map((e, i) => (
        <div key={i} className="inline-error">
          {e.message} {e.hint && <span className="hint">{e.hint}</span>}
        </div>
      ))}
    </div>
  );
}

export function IndicatorsPanel() {
  const { spec, catalog, update } = useBuilder();
  const add = () =>
    update((d) => {
      const def = indicatorDef(catalog, "EMA")!;
      d.indicators = [
        ...(d.indicators ?? []),
        {
          id: newIndicatorId(d, def.fn),
          fn: def.fn,
          inputs: { source: "close" },
          params: Object.fromEntries(def.params.map((p) => [p.name, p.default])),
        },
      ];
    });
  return (
    <section className="panel">
      <div className="panel-head">
        <h3>Indicators</h3>
        <span className="muted">Computed with TA-Lib on daily bars.</span>
        <span className="spacer" />
        <button type="button" className="btn small" onClick={add}>
          + Add indicator
        </button>
      </div>
      {(spec.indicators ?? []).length === 0 && <p className="muted">No indicators. Rules can still use prices and numbers.</p>}
      {(spec.indicators ?? []).map((n, i) => (
        <IndicatorRow key={`${i}-${n.id}`} node={n} index={i} />
      ))}
    </section>
  );
}

type LevelName = "stop_loss" | "take_profit" | "trailing_stop";

const LEVELS: { name: LevelName; label: string; help: string; def: number }[] = [
  { name: "stop_loss", label: "Stop loss", help: "Exit if price moves this far against the entry fill.", def: 0.05 },
  { name: "take_profit", label: "Take profit", help: "Exit with a limit order this far in your favour.", def: 0.1 },
  { name: "trailing_stop", label: "Trailing stop", help: "Stop that follows the best price by this distance.", def: 0.08 },
];

export function RiskPanel() {
  const { spec, update, errors } = useBuilder();
  const risk = spec.risk ?? {};
  return (
    <section className="panel">
      <div className="panel-head">
        <h3>Risk &amp; sizing</h3>
        <span className="muted">Stops are real engine orders placed after the entry fills.</span>
      </div>
      <div className="risk-grid">
        <label className="check">
          <input
            type="checkbox"
            checked={Boolean(risk.allow_short)}
            onChange={(e) =>
              update((d) => {
                d.risk = { ...(d.risk ?? {}), allow_short: e.target.checked };
                if (!e.target.checked && d.rules) {
                  d.rules.short_entry = null;
                  d.rules.short_exit = null;
                }
              })
            }
          />
          Allow short selling
        </label>
        {LEVELS.map((l) => {
          const lv = risk[l.name];
          return (
            <div className="risk-row" key={l.name}>
              <label className="check" title={l.help}>
                <input
                  type="checkbox"
                  checked={Boolean(lv)}
                  onChange={(e) =>
                    update((d) => {
                      d.risk = { ...(d.risk ?? {}), [l.name]: e.target.checked ? { type: "percent", value: l.def } : null };
                    })
                  }
                />
                {l.label}
              </label>
              {lv && (
                <NumOrParam
                  value={lv.value}
                  percent
                  min={0.005}
                  max={0.5}
                  suggestName={`${l.name}_pct`}
                  onChange={(v) =>
                    update((d) => {
                      d.risk = { ...(d.risk ?? {}), [l.name]: { type: "percent", value: v } };
                    })
                  }
                />
              )}
              <span className="muted small">{l.help}</span>
            </div>
          );
        })}
        <div className="risk-row">
          <label>Position size</label>
          <NumOrParam
            value={spec.sizing?.value ?? 0.95}
            percent
            min={0.01}
            max={1}
            suggestName="size_pct"
            onChange={(v) =>
              update((d) => {
                d.sizing = { method: "percent_equity", value: v };
              })
            }
          />
          <span className="muted small">of equity per trade, whole shares, only when flat.</span>
        </div>
      </div>
      {errorsAt(errors, ["risk"]).concat(errorsAt(errors, ["sizing"])).map((e, i) => (
        <div key={i} className="inline-error">
          {e.message}
        </div>
      ))}
    </section>
  );
}

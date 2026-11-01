// Shared builder pieces: context (spec + catalog + errors), number-or-parameter input, operand picker.
import { createContext, useContext } from "react";
import type { Catalog, CatalogIndicator, FieldError, Operand, ParameterDef, StrategySpec } from "../api";

export interface BuilderCtx {
  spec: StrategySpec;
  catalog: Catalog;
  errors: FieldError[];
  update: (fn: (draft: StrategySpec) => void) => void;
}

export const Ctx = createContext<BuilderCtx | null>(null);

/** Access the builder context. */
export function useBuilder(): BuilderCtx {
  const ctx = useContext(Ctx);
  if (!ctx) throw new Error("Builder context missing");
  return ctx;
}

/** Short random id for new condition nodes. */
export function nodeId(prefix = "c"): string {
  return `${prefix}${Math.random().toString(36).slice(2, 7)}`;
}

/** Catalog entry for an indicator function. */
export function indicatorDef(catalog: Catalog, fn: string): CatalogIndicator | undefined {
  return catalog.indicators.find((i) => i.fn === fn);
}

/** Numeric parameters declared on the spec. */
export function numericParams(spec: StrategySpec): [string, ParameterDef][] {
  return Object.entries(spec.parameters ?? {}).filter(([, p]) => p.type === "int" || p.type === "float");
}

/** Pick a parameter name not yet used. */
export function uniqueParamName(spec: StrategySpec, base: string): string {
  const taken = new Set(Object.keys(spec.parameters ?? {}));
  const clean = base.replace(/[^A-Za-z0-9_]/g, "_").replace(/^(\d)/, "_$1");
  if (!taken.has(clean)) return clean;
  let i = 2;
  while (taken.has(`${clean}_${i}`)) i++;
  return `${clean}_${i}`;
}

type NumVal = number | string | { param: string } | undefined;

/**
 * Input for a numeric slot that can be a literal or linked to a strategy parameter.
 * The {x} button links/unlinks: linking creates a parameter seeded with the current value and range.
 */
export function NumOrParam({
  value,
  onChange,
  suggestName,
  min,
  max,
  integer,
  percent,
  width = 80,
}: {
  value: NumVal;
  onChange: (v: number | { param: string }) => void;
  suggestName: string;
  min?: number | null;
  max?: number | null;
  integer?: boolean;
  percent?: boolean;
  width?: number;
}) {
  const { spec, update } = useBuilder();
  const linked = typeof value === "object" && value !== null;
  const scale = percent ? 100 : 1;
  const link = () => {
    const current = typeof value === "number" ? value : Number(value ?? min ?? 1);
    const name = uniqueParamName(spec, suggestName);
    const lo = min ?? (percent ? 0.005 : integer ? 1 : 0);
    const hi = max ?? (percent ? 0.5 : Math.max(current * 4, 10));
    update((d) => {
      d.parameters = d.parameters ?? {};
      d.parameters[name] = {
        type: integer ? "int" : "float",
        default: current,
        min: Math.min(lo, current),
        max: Math.max(hi, current),
        step: integer ? 1 : percent ? 0.005 : undefined,
      };
    });
    onChange({ param: name });
  };
  const unlink = () => {
    if (!linked) return;
    const p = spec.parameters?.[(value as { param: string }).param];
    onChange(typeof p?.default === "number" ? p.default : Number(min ?? 1));
  };
  return (
    <span className="numparam">
      {linked ? (
        <select
          className="param-select"
          value={(value as { param: string }).param}
          onChange={(e) => onChange({ param: e.target.value })}
          style={{ width: width + 30 }}
        >
          {!spec.parameters?.[(value as { param: string }).param] && (
            <option value={(value as { param: string }).param}>{(value as { param: string }).param} (missing)</option>
          )}
          {numericParams(spec).map(([n]) => (
            <option key={n} value={n}>
              ${n}
            </option>
          ))}
        </select>
      ) : (
        <input
          type="number"
          style={{ width }}
          step={integer ? 1 : "any"}
          value={value === undefined || value === "" ? "" : Number(value) * scale}
          onChange={(e) => {
            const raw = e.target.value === "" ? 0 : Number(e.target.value) / scale;
            onChange(integer ? Math.round(raw) : raw);
          }}
        />
      )}
      {percent && !linked && <span className="unit">%</span>}
      <button
        type="button"
        className={`link-btn ${linked ? "on" : ""}`}
        title={linked ? "Unlink from parameter (use a fixed value)" : "Make this a strategy parameter (tunable later)"}
        onClick={linked ? unlink : link}
      >
        {"{x}"}
      </button>
    </span>
  );
}

/** Options for indicator operands: "id" for single-output, "id.output" for multi-output indicators. */
export function seriesOptions(spec: StrategySpec, catalog: Catalog, before?: number) {
  const nodes = (spec.indicators ?? []).slice(0, before);
  const out: { value: string; label: string }[] = [];
  for (const n of nodes) {
    const def = indicatorDef(catalog, n.fn);
    if (!def) continue;
    if (def.outputs.length === 1) out.push({ value: n.id, label: `${n.id} (${n.fn})` });
    else def.outputs.forEach((o) => out.push({ value: `${n.id}.${o}`, label: `${n.id}.${o} (${n.fn})` }));
  }
  return out;
}

type Kind = "price" | "ind" | "const" | "param";

/** Determine which kind of operand a value is. */
function kindOf(op: Operand): Kind {
  if ("ind" in op) return "ind";
  if ("price" in op) return "price";
  if ("param" in op) return "param";
  return "const";
}

/** Picker for one side of a condition: price field, indicator output, number, or parameter. */
export function OperandPicker({ value, onChange }: { value: Operand; onChange: (o: Operand) => void }) {
  const { spec, catalog } = useBuilder();
  const kind = kindOf(value);
  const series = seriesOptions(spec, catalog);
  const params = numericParams(spec);
  const setKind = (k: Kind) => {
    if (k === "price") onChange({ price: "close" });
    else if (k === "ind") {
      const first = series[0]?.value ?? "";
      const [ind, output] = first.split(".");
      onChange(output ? { ind, output } : { ind });
    } else if (k === "param") onChange({ param: params[0]?.[0] ?? "" });
    else onChange({ const: 0 });
  };
  const shift = "shift" in value ? value.shift ?? 0 : 0;
  return (
    <span className="operand">
      <select value={kind} onChange={(e) => setKind(e.target.value as Kind)} className="kind">
        <option value="price">Price</option>
        <option value="ind" disabled={!series.length}>
          Indicator
        </option>
        <option value="const">Number</option>
        <option value="param" disabled={!params.length}>
          Parameter
        </option>
      </select>
      {kind === "price" && "price" in value && (
        <select value={value.price} onChange={(e) => onChange({ ...value, price: e.target.value })}>
          {catalog.price_fields.map((f) => (
            <option key={f}>{f}</option>
          ))}
        </select>
      )}
      {kind === "ind" && "ind" in value && (
        <select
          value={value.output ? `${value.ind}.${value.output}` : value.ind}
          onChange={(e) => {
            const [ind, output] = e.target.value.split(".");
            onChange(output ? { ind, output, shift } : { ind, shift });
          }}
        >
          {!series.some((s) => s.value === (value.output ? `${value.ind}.${value.output}` : value.ind)) && (
            <option value={value.output ? `${value.ind}.${value.output}` : value.ind}>
              {value.ind}
              {value.output ? `.${value.output}` : ""} (missing)
            </option>
          )}
          {series.map((s) => (
            <option key={s.value} value={s.value}>
              {s.label}
            </option>
          ))}
        </select>
      )}
      {kind === "const" && "const" in value && (
        <input type="number" step="any" style={{ width: 80 }} value={value.const}
          onChange={(e) => onChange({ const: Number(e.target.value) })} />
      )}
      {kind === "param" && "param" in value && (
        <select value={value.param} onChange={(e) => onChange({ param: e.target.value })}>
          {params.map(([n]) => (
            <option key={n} value={n}>
              ${n}
            </option>
          ))}
        </select>
      )}
      {(kind === "price" || kind === "ind") && (
        <label className="shift" title="Use the value from N bars ago (0 = current bar). Never negative.">
          <input type="number" min={0} step={1} style={{ width: 44 }} value={shift}
            onChange={(e) => onChange({ ...value, shift: Math.max(0, Math.round(Number(e.target.value) || 0)) } as Operand)} />
          <span>bars ago</span>
        </label>
      )}
    </span>
  );
}

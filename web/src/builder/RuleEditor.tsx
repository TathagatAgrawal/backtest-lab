// Visual editor for condition trees: ALL/ANY groups, NOT, comparisons, crossovers and trend tests.
import type { Condition, Operand, RuleName } from "../api";
import { errorsAt, locText } from "../util";
import { NumOrParam, nodeId, OperandPicker, seriesOptions, useBuilder } from "./shared";

type Path = (string | number)[];

const COMPARE_OPS = ["gt", "gte", "lt", "lte", "crosses_above", "crosses_below"] as const;

/** A sensible default leaf condition, using the first indicator when one exists. */
function defaultLeaf(firstSeries?: string): Condition {
  const left: Operand = { price: "close" };
  if (firstSeries) {
    const [ind, output] = firstSeries.split(".");
    return { id: nodeId(), op: "gt", left, right: output ? { ind, output } : { ind } };
  }
  return { id: nodeId(), op: "gt", left, right: { const: 0 } };
}

/** Convert a leaf to a different operator, keeping operands when possible. */
function changeOp(node: Condition, op: string): Condition {
  const id = "id" in node ? node.id : nodeId();
  const left: Operand = "left" in node ? node.left : "value" in node ? node.value : { price: "close" };
  const right: Operand = "right" in node ? node.right : { const: 0 };
  if (op === "always") return { id, op: "always" };
  if (op === "rising" || op === "falling") return { id, op, value: left, bars: "bars" in node ? node.bars : 1 };
  return { id, op: op as (typeof COMPARE_OPS)[number], left, right };
}

function NodeEditor({ node, path, onChange, onRemove }: {
  node: Condition;
  path: Path;
  onChange: (n: Condition) => void;
  onRemove?: () => void;
}) {
  const { spec, catalog, errors } = useBuilder();
  const first = seriesOptions(spec, catalog)[0]?.value;
  const isLeaf = !("all" in node || "any" in node || "not" in node);
  const myErrors = isLeaf ? errorsAt(errors, path) : errors.filter((e) => locText(e.loc) === locText(path));

  if ("all" in node || "any" in node) {
    const key = "all" in node ? "all" : "any";
    const children = "all" in node ? node.all : node.any;
    const setChildren = (c: Condition[]) => onChange(key === "all" ? { id: node.id, all: c } : { id: node.id, any: c });
    return (
      <div className={`group ${key}`}>
        <div className="group-head">
          <select
            value={key}
            onChange={(e) => onChange(e.target.value === "all" ? { id: node.id, all: children } : { id: node.id, any: children })}
          >
            <option value="all">ALL of (AND)</option>
            <option value="any">ANY of (OR)</option>
          </select>
          <span className="spacer" />
          <button type="button" className="btn tiny secondary" onClick={() => onChange({ id: nodeId("n"), not: node })}>
            NOT
          </button>
          {onRemove && (
            <button type="button" className="btn tiny danger" onClick={onRemove} title="Remove group">
              ✕
            </button>
          )}
        </div>
        {children.map((child, i) => (
          <NodeEditor
            key={("id" in child && child.id) || i}
            node={child}
            path={[...path, key, i]}
            onChange={(n) => setChildren(children.map((c, j) => (j === i ? n : c)))}
            onRemove={children.length > 1 ? () => setChildren(children.filter((_, j) => j !== i)) : undefined}
          />
        ))}
        <div className="group-actions">
          <button type="button" className="btn tiny secondary" onClick={() => setChildren([...children, defaultLeaf(first)])}>
            + condition
          </button>
          <button
            type="button"
            className="btn tiny secondary"
            onClick={() => setChildren([...children, { id: nodeId("g"), any: [defaultLeaf(first)] }])}
          >
            + group
          </button>
        </div>
      </div>
    );
  }

  if ("not" in node) {
    return (
      <div className="group not">
        <div className="group-head">
          <strong>NOT</strong>
          <span className="spacer" />
          <button type="button" className="btn tiny secondary" onClick={() => onChange(node.not)}>
            remove NOT
          </button>
          {onRemove && (
            <button type="button" className="btn tiny danger" onClick={onRemove}>
              ✕
            </button>
          )}
        </div>
        <NodeEditor node={node.not} path={[...path, "not"]} onChange={(n) => onChange({ id: node.id, not: n })} />
      </div>
    );
  }

  const op = node.op;
  return (
    <div className="leaf">
      <div className="leaf-row">
        {"left" in node && <OperandPicker value={node.left} onChange={(left) => onChange({ ...node, left })} />}
        {"value" in node && <OperandPicker value={node.value} onChange={(value) => onChange({ ...node, value })} />}
        <select className="op" value={op} onChange={(e) => onChange(changeOp(node, e.target.value))}>
          {catalog.operators.map((o) => (
            <option key={o.op} value={o.op} title={o.description}>
              {o.label}
            </option>
          ))}
        </select>
        {"right" in node && <OperandPicker value={node.right} onChange={(right) => onChange({ ...node, right })} />}
        {"bars" in node && (
          <>
            <NumOrParam value={node.bars} integer min={1} max={500} suggestName="trend_bars" width={56}
              onChange={(bars) => onChange({ ...node, bars })} />
            <span className="muted">bars</span>
          </>
        )}
        <span className="spacer" />
        <button type="button" className="btn tiny secondary" title="Negate" onClick={() => onChange({ id: nodeId("n"), not: node })}>
          NOT
        </button>
        {onRemove && (
          <button type="button" className="btn tiny danger" onClick={onRemove} title="Remove condition">
            ✕
          </button>
        )}
      </div>
      {myErrors.map((e, i) => (
        <div key={i} className="inline-error">
          {e.message} {e.hint && <span className="hint">{e.hint}</span>}
        </div>
      ))}
    </div>
  );
}

const DESCRIPTIONS: Record<RuleName, string> = {
  long_entry: "Buy when…",
  long_exit: "Sell the long position when…",
  short_entry: "Sell short when…",
  short_exit: "Buy back the short when…",
};

/** Editor for one of the four rules; null means the rule is off. */
export function RuleEditor({ name, title, disabled }: { name: RuleName; title: string; disabled?: string }) {
  const { spec, catalog, update } = useBuilder();
  const node = spec.rules?.[name] ?? null;
  const set = (n: Condition | null) =>
    update((d) => {
      d.rules = { ...(d.rules ?? {}), [name]: n };
    });
  const first = seriesOptions(spec, catalog)[0]?.value;
  return (
    <div className={`rule ${disabled ? "disabled" : ""}`}>
      <div className="rule-head">
        <h4>{title}</h4>
        <span className="muted">{DESCRIPTIONS[name]}</span>
        <span className="spacer" />
        {node && !disabled && (
          <button type="button" className="btn tiny secondary" onClick={() => set(null)}>
            Remove rule
          </button>
        )}
      </div>
      {disabled ? (
        <p className="muted">{disabled}</p>
      ) : node === null ? (
        <button type="button" className="btn small secondary" onClick={() => set({ id: nodeId("g"), all: [defaultLeaf(first)] })}>
          + Add rule
        </button>
      ) : (
        <>
          <NodeEditor node={node} path={["rules", name]} onChange={set} />
          {!("all" in node || "any" in node) && (
            <button type="button" className="btn tiny secondary" onClick={() => set({ id: nodeId("g"), all: [node, defaultLeaf(first)] })}>
              + condition
            </button>
          )}
        </>
      )}
    </div>
  );
}

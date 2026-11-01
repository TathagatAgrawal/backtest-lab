// Shared UI helpers: number formatting, a tiny safe Markdown renderer, and error display.
import { Fragment, type ReactNode } from "react";
import { ApiError, type FieldError, type MetricInfo } from "./api";

/** Format a metric value according to its catalog format (money uses ``currency`` when given). */
export function fmt(value: number | null | undefined, kind: MetricInfo["fmt"] = "num", currency?: string | null): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  switch (kind) {
    case "pct":
      return `${(value * 100).toFixed(2)}%`;
    case "int":
      return Math.round(value).toLocaleString();
    case "money":
      return currency ? money(value, currency) : value.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    default:
      return value.toFixed(2);
  }
}

/** Format an amount in a currency, e.g. "$1,234.50" or "₹1,234.50" (Indian digit grouping for INR). */
export function money(value: number, currency: string, compact = false): string {
  try {
    return new Intl.NumberFormat(currency === "INR" ? "en-IN" : "en-US", {
      style: "currency",
      currency,
      notation: compact ? "compact" : "standard",
      maximumFractionDigits: compact ? 2 : 2,
    }).format(value);
  } catch {
    return `${value.toLocaleString()} ${currency}`;
  }
}

/** Country name to flag emoji for the few countries we label. */
export function flag(country: string | null | undefined): string {
  return country === "India" ? "🇮🇳" : country === "United States" ? "🇺🇸" : "🌐";
}

/** Format an ISO timestamp as a date. */
export function fmtDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  return iso.slice(0, 10);
}

/** Render inline Markdown (bold, inline code) as React nodes without using innerHTML. */
function inline(text: string): ReactNode[] {
  const parts = text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
  return parts.map((p, i) => {
    if (p.startsWith("**") && p.endsWith("**")) return <strong key={i}>{p.slice(2, -2)}</strong>;
    if (p.startsWith("`") && p.endsWith("`")) return <code key={i}>{p.slice(1, -1)}</code>;
    return <Fragment key={i}>{p}</Fragment>;
  });
}

/** Render a small subset of Markdown: headings, paragraphs, lists with one level of nested bullets. */
export function Markdown({ text }: { text: string }) {
  type Item = { text: string; subs: string[] };
  const blocks: ReactNode[] = [];
  let list: { ordered: boolean; items: Item[] } | null = null;
  const flush = () => {
    if (!list) return;
    const items = list.items.map((it, i) => (
      <li key={i}>
        {inline(it.text)}
        {it.subs.length > 0 && (
          <ul>
            {it.subs.map((sub, j) => (
              <li key={j}>{inline(sub)}</li>
            ))}
          </ul>
        )}
      </li>
    ));
    blocks.push(list.ordered ? <ol key={blocks.length}>{items}</ol> : <ul key={blocks.length}>{items}</ul>);
    list = null;
  };
  for (const raw of text.split("\n")) {
    const line = raw.trimEnd();
    const sub = raw.match(/^\s{2,}[-*]\s+(.*)$/);
    if (sub && list && list.items.length) {
      list.items[list.items.length - 1].subs.push(sub[1]);
      continue;
    }
    const item = line.match(/^(\d+\.|[-*])\s+(.*)$/);
    if (item) {
      const ordered = item[1] !== "-" && item[1] !== "*";
      if (!list || list.ordered !== ordered) {
        flush();
        list = { ordered, items: [] };
      }
      list.items.push({ text: item[2], subs: [] });
      continue;
    }
    flush();
    if (!line) continue;
    const h = line.match(/^(#{1,3})\s+(.*)$/);
    if (h) {
      blocks.push(h[1].length === 1 ? <h3 key={blocks.length}>{inline(h[2])}</h3> : <h4 key={blocks.length}>{inline(h[2])}</h4>);
    } else {
      blocks.push(<p key={blocks.length}>{inline(line)}</p>);
    }
  }
  flush();
  return <div className="markdown">{blocks}</div>;
}

/** Turn an error location like ["rules","long_entry","all",1] into "rules.long_entry.all[1]". */
export function locText(loc: (string | number)[]): string {
  return loc.map((p, i) => (typeof p === "number" ? `[${p}]` : i ? `.${p}` : p)).join("");
}

/** Show an error from the API (with per-field details) or any other thrown error. */
export function ErrorBox({ error }: { error: unknown }) {
  if (!error) return null;
  if (error instanceof ApiError) {
    return (
      <div className="error-box">
        <strong>{error.message}</strong>
        {error.detail && <div>{error.detail}</div>}
        {error.errors.length > 0 && <FieldErrors errors={error.errors} />}
      </div>
    );
  }
  return <div className="error-box">{String(error instanceof Error ? error.message : error)}</div>;
}

/** List of located validation errors with hints. */
export function FieldErrors({ errors }: { errors: FieldError[] }) {
  return (
    <ul className="field-errors">
      {errors.map((e, i) => (
        <li key={i}>
          <code>{locText(e.loc)}</code> {e.message}
          {e.hint && <div className="hint">{e.hint}</div>}
        </li>
      ))}
    </ul>
  );
}

/** Errors whose location starts with the given prefix. */
export function errorsAt(errors: FieldError[], prefix: (string | number)[]): FieldError[] {
  return errors.filter((e) => prefix.every((p, i) => e.loc[i] === p));
}

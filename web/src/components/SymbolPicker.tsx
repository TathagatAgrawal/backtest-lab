// Symbol search: fuzzy matching on ticker or company name (US + India), keyboard navigable, plus a details card.
import { useEffect, useRef, useState } from "react";
import { api, type SymbolInfo, type SymbolResult } from "../api";
import { flag, money } from "../util";

const TYPE_LABEL: Record<string, string> = { EQUITY: "Stock", ETF: "ETF", INDEX: "Index", CRYPTO: "Crypto", FUND: "Fund" };

/** Combobox that searches symbols as you type and reports the chosen ticker. */
export function SymbolPicker({ value, onChange }: { value: string; onChange: (symbol: string) => void }) {
  const [text, setText] = useState(value);
  const [results, setResults] = useState<SymbolResult[]>([]);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const [loading, setLoading] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const timer = useRef<number | undefined>(undefined);
  const seq = useRef(0);
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => setText(value), [value]);

  useEffect(() => {
    const close = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, []);

  const search = (q: string) => {
    window.clearTimeout(timer.current);
    if (!q.trim()) {
      setResults([]);
      return;
    }
    timer.current = window.setTimeout(async () => {
      const mine = ++seq.current;
      setLoading(true);
      try {
        const r = await api.searchSymbols(q.trim(), 10);
        if (mine !== seq.current) return; // a newer query superseded this one
        setResults(r.results);
        setActive(0);
        setNote(r.directory_refreshing && r.directory_size < 100 ? "Building the symbol directory (first run)…" : null);
      } catch {
        if (mine === seq.current) setResults([]);
      } finally {
        if (mine === seq.current) setLoading(false);
      }
    }, 150);
  };

  const choose = (r: SymbolResult) => {
    window.clearTimeout(timer.current);
    seq.current++; // ignore any search still in flight
    setText(r.symbol);
    setOpen(false);
    onChange(r.symbol);
  };

  return (
    <div className="symbol-picker" ref={box}>
      <input
        value={text}
        placeholder="Search ticker or company, e.g. Apple, RELIANCE, Nifty"
        onChange={(e) => {
          setText(e.target.value);
          setOpen(true);
          search(e.target.value);
        }}
        onFocus={(e) => {
          e.target.select();
          if (text) {
            setOpen(true);
            search(text);
          }
        }}
        onKeyDown={(e) => {
          if (!open || !results.length) {
            if (e.key === "Enter") onChange(text.trim().toUpperCase());
            return;
          }
          if (e.key === "ArrowDown") {
            e.preventDefault();
            setActive((a) => Math.min(a + 1, results.length - 1));
          } else if (e.key === "ArrowUp") {
            e.preventDefault();
            setActive((a) => Math.max(a - 1, 0));
          } else if (e.key === "Enter") {
            e.preventDefault();
            choose(results[active]);
          } else if (e.key === "Escape") {
            setOpen(false);
          }
        }}
        onBlur={() => {
          // Leaving the box accepts a typed ticker even without picking from the list, so the
          // run never silently keeps a previously selected symbol.
          setOpen(false);
          const typed = text.trim().toUpperCase();
          if (typed && typed !== value) onChange(typed);
        }}
      />
      {open && (results.length > 0 || loading || note) && (
        <ul className="symbol-results" role="listbox">
          {note && <li className="muted small">{note}</li>}
          {loading && !results.length && <li className="muted small">Searching…</li>}
          {results.map((r, i) => (
            <li
              key={r.symbol}
              role="option"
              aria-selected={i === active}
              className={i === active ? "active" : ""}
              onMouseEnter={() => setActive(i)}
              onMouseDown={(e) => {
                e.preventDefault();
                choose(r);
              }}
            >
              <span className="sym">{r.symbol}</span>
              <span className="name">{r.name}</span>
              <span className="meta">
                {flag(r.country)} {r.exchange} · {TYPE_LABEL[r.type] ?? r.type}
                {r.currency ? ` · ${r.currency}` : ""}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** Compact details for the selected symbol (name, exchange, sector, market cap, session, description). */
export function SymbolCard({ symbol }: { symbol: string }) {
  const [info, setInfo] = useState<SymbolInfo | null>(null);
  const [more, setMore] = useState(false);

  useEffect(() => {
    let alive = true;
    setInfo(null);
    if (symbol) api.symbolInfo(symbol).then((i) => alive && setInfo(i)).catch(() => alive && setInfo(null));
    return () => {
      alive = false;
    };
  }, [symbol]);

  if (!symbol) return null;
  if (!info) return <div className="symbol-card muted small">Loading {symbol}…</div>;
  if (!info.found) return <div className="symbol-card warn-box small">No details found for {symbol}. Check the ticker.</div>;
  const ccy = info.currency ?? "USD";
  return (
    <div className="symbol-card">
      <div className="symbol-card-head">
        <strong>{info.name ?? info.symbol}</strong>
        <span className="muted">
          {flag(info.country)} {info.symbol} · {info.exchange} · {TYPE_LABEL[info.type ?? ""] ?? info.type} · {ccy}
        </span>
      </div>
      <div className="symbol-facts">
        {info.sector && (
          <span>
            {info.sector}
            {info.industry ? ` · ${info.industry}` : ""}
          </span>
        )}
        {info.market_cap ? <span>Mkt cap {money(info.market_cap, ccy, true)}</span> : null}
        {info.week52_low && info.week52_high ? (
          <span>
            52w {money(info.week52_low, ccy)} – {money(info.week52_high, ccy)}
          </span>
        ) : null}
        {info.pe_ratio ? <span>P/E {info.pe_ratio.toFixed(1)}</span> : null}
        {info.session && (
          <span title={info.session.venue}>
            Session {info.session.open}–{info.session.close} {info.session.timezone.split("/")[1]?.replace("_", " ")}
          </span>
        )}
      </div>
      {info.description && (
        <p className="small muted desc">
          {more ? info.description : `${info.description.slice(0, 180)}${info.description.length > 180 ? "…" : ""}`}
          {info.description.length > 180 && (
            <button type="button" className="link-like" onClick={() => setMore(!more)}>
              {more ? " less" : " more"}
            </button>
          )}
        </p>
      )}
      {info.type === "INDEX" && (
        <p className="small muted">Indices are not directly tradable; results show the index itself, without fund costs.</p>
      )}
    </div>
  );
}

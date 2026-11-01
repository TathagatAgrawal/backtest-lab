// Typed client for the backend REST API (/api/v1) plus the strategy spec types.

export type Num = number | { param: string };

export interface ParameterDef {
  type: "int" | "float" | "bool" | "choice";
  default: number | boolean | string;
  min?: number | null;
  max?: number | null;
  step?: number | null;
  choices?: string[] | null;
  label?: string | null;
  description?: string | null;
  optimize?: boolean;
}

export interface IndicatorNode {
  id: string;
  fn: string;
  inputs?: Record<string, string>;
  params?: Record<string, number | string | { param: string }>;
}

export type Operand =
  | { ind: string; output?: string | null; shift?: number }
  | { price: string; shift?: number }
  | { const: number }
  | { param: string };

export type Condition =
  | { id?: string | null; all: Condition[] }
  | { id?: string | null; any: Condition[] }
  | { id?: string | null; not: Condition }
  | { id?: string | null; op: "gt" | "gte" | "lt" | "lte" | "crosses_above" | "crosses_below"; left: Operand; right: Operand }
  | { id?: string | null; op: "rising" | "falling"; value: Operand; bars: number | { param: string } }
  | { id?: string | null; op: "always" };

export type RuleName = "long_entry" | "long_exit" | "short_entry" | "short_exit";

export interface PercentLevel {
  type?: "percent";
  value: Num;
}

export interface StrategySpec {
  spec_version?: "1.0";
  kind?: "strategy";
  metadata: { name: string; description?: string | null; tags?: string[]; preset_id?: string | null };
  parameters?: Record<string, ParameterDef>;
  parameter_constraints?: string[];
  data?: { base_timeframe?: "1d"; price_adjustment?: "total_return" };
  indicators?: IndicatorNode[];
  rules?: Partial<Record<RuleName, Condition | null>>;
  risk?: {
    allow_short?: boolean;
    stop_loss?: PercentLevel | null;
    take_profit?: PercentLevel | null;
    trailing_stop?: PercentLevel | null;
  };
  sizing?: { method?: "percent_equity"; value: Num };
}

export interface CatalogParam {
  name: string;
  type: string;
  default: number | string;
  min: number | null;
  max: number | null;
  description: string;
}

export interface CatalogIndicator {
  fn: string;
  title: string;
  category: string;
  description: string;
  inputs: string[];
  source_default: string | null;
  params: CatalogParam[];
  outputs: string[];
  overlay: boolean;
  backend: string;
}

export interface MetricInfo {
  label: string;
  fmt: "pct" | "num" | "int" | "money";
  source: string;
  group: string;
}

export interface Catalog {
  indicators: CatalogIndicator[];
  operators: { op: string; label: string; kind: string; description: string }[];
  price_fields: string[];
  metrics: Record<string, MetricInfo>;
  objectives: Record<string, string>;
  constraint_metrics: string[];
}

export interface ParamRange {
  include: boolean;
  min?: number | null;
  max?: number | null;
  step?: number | null;
}

export interface OptimizationConfig {
  method: "grid" | "random" | "tpe";
  n_trials: number;
  seed?: number;
  objective: string;
  constraints: { metric: string; op: ">=" | "<="; value: number }[];
  space: Record<string, ParamRange>;
  validation: {
    mode: "none" | "holdout" | "walk_forward";
    train_fraction: number;
    folds: number;
    oos_fraction: number;
    anchored: boolean;
  };
  top_k: number;
}

export type BadgeLevel = "likely_overfit" | "caution" | "looks_robust";

export interface FoldResult {
  fold: number;
  is_start: string;
  is_end: string;
  oos_start: string | null;
  oos_end: string | null;
  best_params: Record<string, number | string | boolean> | null;
  best_is: Metrics | null;
  oos: Metrics | null;
  n_feasible: number;
  n_trials: number;
}

export interface OptimizationSummary {
  objective: string;
  objective_label?: string;
  best_params: Record<string, number | string | boolean> | null;
  best_is: Metrics | null;
  oos: Metrics | null;
  oos_curve?: [number, number][] | null;
  dsr?: number | null;
  wfe?: number | null;
  stability?: number | null;
  top_robust?: { params: Record<string, number>; objective: number; neighbour_median: number | null; stability: number | null; robust_score: number | null; neighbours: number }[];
  folds: FoldResult[];
  badge: { level: BadgeLevel; rules: { level: BadgeLevel; text: string }[] };
  counts: { trials: number; per_fold?: number; folds?: number; feasible?: number };
  dims?: { name: string; kind: string; low: number | null; high: number | null; step: number | null; choices: unknown[] | null }[];
}

export interface Optimization {
  id: string;
  strategy_id: string | null;
  strategy_version_id: string | null;
  strategy_name: string;
  version: number | null;
  symbol: string;
  symbol_name: string | null;
  currency: string | null;
  start: string;
  end: string | null;
  config: OptimizationConfig;
  run_config: RunConfig;
  status: RunStatus;
  progress: number | null;
  progress_msg: string | null;
  error: { message: string; code?: string; hint?: string | null } | null;
  summary: OptimizationSummary | null;
  trials_done: number | null;
  duration_ms: number | null;
  created_at: string;
  grid_size?: number;
}

export interface Trial {
  id: number;
  number: number;
  fold: number;
  segment: "is" | "oos" | "neighborhood";
  params: Record<string, number | string | boolean>;
  metrics: Metrics | null;
  objective: number | null;
  feasible: boolean;
  reason: string | null;
}

export interface Preset {
  id: string;
  name: string;
  description: string;
  tags: string[];
  difficulty: string;
  spec: StrategySpec;
  tutorial?: string;
}

export interface Version {
  id: string;
  strategy_id: string;
  version: number;
  spec: StrategySpec;
  spec_hash: string;
  change_note: string | null;
  created_at: string;
}

export interface Strategy {
  id: string;
  name: string;
  description: string | null;
  preset_id: string | null;
  latest_version: number;
  created_at: string;
  updated_at: string;
  runs?: number;
  latest?: Version;
}

export type Metrics = Record<string, number | null>;

export type RunStatus = "queued" | "running" | "succeeded" | "failed" | "cancelled" | "interrupted";

export interface Run {
  id: string;
  strategy_id: string | null;
  strategy_version_id: string | null;
  strategy_name: string;
  version: number | null;
  symbol: string;
  symbol_name: string | null;
  currency: string | null;
  start: string;
  end: string | null;
  params: Record<string, unknown>;
  run_config: RunConfig;
  status: RunStatus;
  progress: number | null;
  progress_msg: string | null;
  error: { message: string; code?: string; hint?: string | null } | null;
  metrics: Metrics | null;
  benchmark_metrics: Metrics | null;
  warnings: { code: string; message: string; ts?: string }[] | null;
  manifest?: {
    assumptions: Record<string, string>;
    data: Record<string, unknown>;
    engine_version: string;
    currency?: string;
    symbol?: Partial<SymbolInfo>;
  } | null;
  files: Record<string, string> | null;
  duration_ms: number | null;
  created_at: string;
}

export interface RunConfig {
  symbol: string;
  start: string;
  end?: string | null;
  initial_capital: number;
  commission_pct: number;
  fill_timing: "next_open" | "on_close";
  slippage_bps: number;
  spread_bps: number;
  seed?: number;
}

export interface SymbolResult {
  symbol: string;
  name: string;
  exchange: string;
  type: string;
  currency: string;
  country: string;
  market: string | null;
  isin?: string | null;
  score: number;
}

export interface SymbolInfo {
  symbol: string;
  name?: string;
  exchange?: string;
  type?: string;
  currency?: string;
  country?: string;
  market?: string | null;
  sector?: string;
  industry?: string;
  market_cap?: number;
  website?: string;
  description?: string;
  week52_low?: number;
  week52_high?: number;
  pe_ratio?: number;
  dividend_yield?: number;
  beta?: number;
  avg_volume?: number;
  isin?: string;
  session?: { timezone: string; open: string; close: string; venue: string };
  found: boolean;
}

export interface PreviewResult {
  symbol: string;
  bars: { time: number[]; open: number[]; high: number[]; low: number[]; close: number[]; volume: number[] };
  indicators: Record<string, (number | null)[]>;
  signals: Record<RuleName, number[]>;
  warmup_bars: number;
}

export interface FieldError {
  loc: (string | number)[];
  code: string;
  message: string;
  hint: string | null;
}

export class ApiError extends Error {
  status: number;
  code: string;
  errors: FieldError[];
  detail: string | null;

  constructor(status: number, body: { title?: string; code?: string; errors?: FieldError[]; detail?: string | null }) {
    super(body.title ?? `HTTP ${status}`);
    this.status = status;
    this.code = body.code ?? "error";
    this.errors = body.errors ?? [];
    this.detail = body.detail ?? null;
  }
}

/** Perform a JSON request and throw ApiError on problem+json responses. */
async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await fetch(`/api/v1${path}`, {
    method,
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (res.status === 204) return undefined as T;
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new ApiError(res.status, data);
  return data as T;
}

export const api = {
  catalog: () => request<Catalog>("GET", "/catalog"),
  presets: () => request<Preset[]>("GET", "/presets"),
  preset: (id: string) => request<Preset>("GET", `/presets/${id}`),
  strategies: () => request<Strategy[]>("GET", "/strategies"),
  strategy: (id: string) => request<Strategy>("GET", `/strategies/${id}`),
  createStrategy: (body: { spec?: StrategySpec; from_preset?: string }) => request<Strategy>("POST", "/strategies", body),
  deleteStrategy: (id: string) => request<void>("DELETE", `/strategies/${id}`),
  versions: (id: string) => request<Version[]>("GET", `/strategies/${id}/versions`),
  saveVersion: (id: string, spec: StrategySpec, change_note?: string) =>
    request<Version>("POST", `/strategies/${id}/versions`, { spec, change_note }),
  validate: (spec: StrategySpec) =>
    request<{ valid: boolean; warmup_bars: number; params: Record<string, unknown> }>("POST", "/strategies:validate", { spec }),
  preview: (spec: StrategySpec, symbol: string, start: string, end?: string) =>
    request<PreviewResult>("POST", "/preview", { spec, symbol, start, end: end || null }),
  backtest: (body: { strategy_id?: string; strategy_version_id?: string; spec?: StrategySpec; run_config: RunConfig }) =>
    request<Run>("POST", "/backtests", body),
  runs: (strategyId?: string) => request<Run[]>("GET", `/runs${strategyId ? `?strategy_id=${strategyId}` : ""}`),
  run: (id: string) => request<Run>("GET", `/runs/${id}`),
  cancelRun: (id: string) => request<Run>("POST", `/runs/${id}/cancel`),
  optimize: (body: { strategy_id: string; config: OptimizationConfig; run_config: RunConfig }) =>
    request<Optimization>("POST", "/optimizations", body),
  optimizations: (strategyId?: string) =>
    request<Optimization[]>("GET", `/optimizations${strategyId ? `?strategy_id=${strategyId}` : ""}`),
  optimization: (id: string) => request<Optimization>("GET", `/optimizations/${id}`),
  trials: (id: string) => request<Trial[]>("GET", `/optimizations/${id}/trials`),
  cancelOptimization: (id: string) => request<Optimization>("POST", `/optimizations/${id}/cancel`),
  promote: (id: string, params: Record<string, unknown>, change_note?: string) =>
    request<{ version: Version; run: Run | null }>("POST", `/optimizations/${id}/promote`, { params, change_note }),
  xlsxUrl: (id: string) => `/api/v1/runs/${id}/report.xlsx`,
  searchSymbols: (q: string, limit = 10) =>
    request<{ results: SymbolResult[]; directory_size: number; directory_refreshing: boolean }>(
      "GET",
      `/symbols/search?q=${encodeURIComponent(q)}&limit=${limit}`,
    ),
  symbolInfo: (symbol: string) => request<SymbolInfo>("GET", `/symbols/${encodeURIComponent(symbol)}`),
  artifact: <T,>(id: string, name: string) => request<T>("GET", `/runs/${id}/${name}`),
  csvUrl: (id: string, name: string) => `/api/v1/runs/${id}/${name}?format=csv`,
};

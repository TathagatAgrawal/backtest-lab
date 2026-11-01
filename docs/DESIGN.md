# Stratify — Design Document

**Product:** Stratify, a strategy backtesting platform · **Repo:** `stratify-backtester` · **Status:** Draft v1.1, ready for implementation review · **Date:** 2026-11-01

**Revision v1.1 (2026-11-01):** (1) Backtest results are stored as **CSV** files (§7.5). (2) The product ships as a **hosted web app first**, for a closed beta; the desktop app comes later (§3.4, §15). (3) PDF reports are generated with **Typst**, and there are **Excel reports** with a summary and a trade log (§11.5).

> Stratify is a research tool. Nothing it produces is financial advice. Backtested performance is hypothetical, is subject to the assumptions documented in §5.5, and does not predict future results.

---

## Table of contents

0. [Critical questions and working assumptions](#0-critical-questions-and-working-assumptions)
1. [Executive summary and guiding principles](#1-executive-summary-and-guiding-principles)
2. [Personas and key user journeys](#2-personas-and-key-user-journeys)
3. [System architecture](#3-system-architecture)
4. [Strategy spec (SSS v1)](#4-strategy-spec-sss-v1)
5. [Engine selection and integration](#5-engine-selection-and-integration)
6. [Optimization design](#6-optimization-design)
7. [Data layer](#7-data-layer)
8. [Database schema](#8-database-schema)
9. [API design](#9-api-design)
10. [GUI design](#10-gui-design)
11. [Reporting and metrics spec](#11-reporting-and-metrics-spec)
12. [Testing and validation strategy](#12-testing-and-validation-strategy)
13. [Security and extensibility](#13-security-and-extensibility)
14. [Packaging, deployment, observability](#14-packaging-deployment-observability)
15. [Phased roadmap](#15-phased-roadmap)
16. [Risks, open questions, assumptions](#16-risks-open-questions-assumptions)
- [Appendix A: Sources](#appendix-a-sources)
- [Appendix B: Repository layout](#appendix-b-repository-layout)

---

## 0. Critical questions and working assumptions

These five questions would change the architecture. None of them blocks the design, so each has a stated assumption, and the document proceeds on that basis. **Q1 and Q4 are the ones I most need you to confirm.**

| # | Question | Why it matters | Working assumption |
|---|----------|----------------|--------------------|
| Q1 | **Who uses the hosted beta: only the internal team, or invited external testers?** | Once Stratify is hosted, *we* fetch market data and show it to other people. Yahoo's data is for personal use only. That is a tolerable risk for an internal team, but not for external users. | **Internal team plus a few named collaborators** for the closed beta, on yfinance. **Before any external tester signs in, switch to a licensed vendor** whose plan allows display to our users (§7.7). |
| Q2 | **What is the primary market and bar resolution?** | Free intraday history is shallow. Futures and options need contract and roll handling that equities do not. | **US equities, ETFs, and indices on daily bars** for the MVP. Intraday (1m–4h) comes from bring-your-own-key providers. Crypto and FX come in Phase 3. Futures and options are out of scope. |
| Q3 | **Is a TypeScript web frontend acceptable alongside the Python core?** | The strategy builder UX is far better in React than in a Python-native UI framework (§3.3). The cost is a second language in the repo. | **Yes.** React + TypeScript, built to static files and served by the Python backend. No Node.js is needed at runtime. |
| Q4 | **Should users be able to run arbitrary Python inside strategies?** | Arbitrary code would require a real sandbox before any hosted release. | **No arbitrary code in specs.** Specs use a safe, declarative expression language. Custom Python indicators are a local-only plugin feature for trusted users, with automatic causality checks (§13). |
| Q5 | **Should survivorship-bias-free universes (including delisted symbols) be a requirement for v1?** | Free data sources omit delisted tickers, which inflates universe backtests. | **Not required for v1.** The UI shows a prominent warning on universe runs, and the data layer models `delisted_at` so licensed data can fill it later (§7.6). |

---

## 1. Executive summary and guiding principles

### 1.1 Summary

Stratify is a **strategy research workbench**, delivered first as a **hosted web app** (closed beta) so the core and the user journeys can be tested and iterated quickly. A desktop app follows once the core is proven. Users design strategies in a visual rule builder or by sending JSON to an API. They backtest those strategies on one or many symbols and timeframes, optimize parameters with protection against overfitting, and review thorough reports. Every run is stored in a searchable history.

Stratify is **not a backtesting engine**. It is a translation and orchestration layer around an established engine. The key decisions are:

| Decision | Choice | Main alternative rejected |
|----------|--------|---------------------------|
| Simulation engine | **NautilusTrader** (LGPL-3.0, Rust core, event-driven, very active) | vectorbt: excellent fit for parameter sweeps, but **Commons Clause forbids selling** a product whose value derives from it. Zipline-reloaded is the runner-up (§5.2). |
| Cross-validation oracle (tests only, never shipped) | **vectorbt** (vectorized, an independent implementation) plus **bt** for rebalancing presets | backtesting.py (AGPL; usable only in tests, with weaker stop and portfolio support) |
| Indicators | **TA-Lib** (BSD) as primary, **pandas-ta-classic** (MIT) for indicators TA-Lib lacks | pandas-ta: the original repository is gone, and the last PyPI release was in 2025 |
| Metrics | **empyrical-reloaded** (Apache-2.0) for return metrics, **NautilusTrader statistics** for trade metrics, **quantstats** (Apache-2.0) for HTML tearsheets and cross-checks | Reimplementing metric formulas ourselves |
| Optimization | **Optuna** (MIT): grid, random, TPE, and NSGA-II samplers, with resumable storage in Postgres | scikit-optimize: last release was in 2024 |
| Backend / API | **FastAPI + Pydantic v2** (MIT). JSON Schema and OpenAPI are generated from the same models. | Django REST: heavier, and it does not generate JSON Schema from typed models |
| Deployment | **Hosted web app first** (closed beta): Docker Compose on one VM, behind Caddy for TLS. Desktop app later (Phase 5). | Desktop first: slower feedback loop, and installers and signing before the core is proven |
| Storage | **Postgres** (metadata, history, job queue, Optuna trials) + **CSV files** for backtest results (trades, equity, fills, metrics) + **Parquet** for the internal market-data cache only, in an object store (local volume for the beta, S3-compatible later) | Parquet for results: smaller and typed, but less familiar and not openable in a spreadsheet |
| Job queue | **Procrastinate** (MIT, Postgres-based, supports aborting running jobs) | Celery or RQ: they need Redis or RabbitMQ, which is one more service to run |
| Reports | **Typst** for PDF (typst-py binding, Apache-2.0; charts as matplotlib SVG). **XlsxWriter** for Excel workbooks with a summary and a filterable trade log. Self-contained HTML. | WeasyPrint for PDF (HTML/CSS layout is weaker for paged reports). Plotly→Kaleido for static charts (Kaleido 1.x needs Chrome installed in the container). |
| GUI | **React + TypeScript SPA**, served by FastAPI. Uses TradingView Lightweight Charts (Apache-2.0), Plotly.js (MIT), and react-querybuilder (MIT). | Streamlit or NiceGUI: their rerun and stateful-widget models fit a nested drag-and-drop rule builder poorly |
| Data | Closed internal beta: **yfinance** (personal-use terms, internal team only). **Before external users:** a licensed vendor (Tiingo, Massive (formerly Polygon.io), or Alpaca) on a plan that allows display to our users. All sources sit behind a provider interface. | Running a public service on Yahoo data |

### 1.2 Guiding principles

1. **One spec, one execution path.** The GUI, API, SDK, MCP server, optimizer, and walk-forward all compile the same spec through the same adapter into the same engine.
2. **Never write simulation logic.** Fills, order matching, stops, cash, positions, and PnL belong to the engine. Our execution-path code is limited to the glue listed in §5.7.
3. **Causality by construction, then by test.** The spec grammar cannot express look-ahead: there are no negative shifts and no centered windows. Every series carries an `available_at` timestamp. Property tests prove that truncating future data never changes past decisions.
4. **Reproducible by default.** Each run stores a manifest containing the spec hash, the parameters, a data snapshot hash, library versions, and seeds. Re-running from the manifest must reproduce the results exactly.
5. **Honest about assumptions.** Every report shows the execution model, cost model, adjustment mode, and known biases.
6. **Self-describing.** The parameter, indicator, and operator catalogs are machine-readable. Errors say what was wrong, where, and how to fix it.
7. **Commercial-ready from day one.** Every dependency passes a license gate, enforced in CI (§5.3). Data sources sit behind a provider interface with license metadata.
8. **Hosted first, desktop ready.** Storage, queue, and artifact access sit behind interfaces. The later desktop app swaps in local implementations (SQLite, an in-process queue, the local filesystem) without changing the core (§3.5).
9. **Familiar outputs.** Results are CSV files and Excel workbooks that users can open directly, plus PDF reports for sharing.

---

## 2. Personas and key user journeys

### 2.1 Personas

| Persona | Description | Needs | Primary interface |
|---------|-------------|-------|-------------------|
| **Maya, the discretionary trader** | Trades stocks and ETFs. Knows what RSI and moving averages are. Does not code. | Start from presets, tweak rules visually, understand whether an idea works, and avoid fooling herself. | GUI |
| **Raj, the quant hobbyist / power user** | Writes Python and has used backtrader or vectorbt. Tired of rewriting boilerplate. | Expressive rules, multi-timeframe logic, universe runs, serious optimization, walk-forward, exports, and custom indicators. | GUI + formula editor + Python SDK |
| **An AI coding agent** | Called by a user (for example, "test whether a 200-day trend filter improves this strategy"). | A discoverable schema, strict validation with actionable errors, deterministic results, and a compact JSON summary. | REST API / MCP server / SDK |

### 2.2 Key journeys

**J1. First backtest (Maya, under 3 minutes).** Sign in with Google or GitHub (invite-only beta) → onboarding opens the Preset Gallery → pick "SMA Crossover" → read the inline tutorial panel → "Clone to my workspace" → choose `SPY`, `2010-01-01 → today`, `1d` → Run. If the symbol isn't cached yet, the server downloads its data first, with a progress bar. The report opens: equity curve vs. buy-and-hold `SPY`, metrics, and a trade list on the price chart.

**J2. Build a custom multi-timeframe strategy (Raj).** New strategy → add an indicator `EMA(close, 50)` on `1d` and `RSI(close, 14)` on `1h` → entry rule `close[1d] > ema50[1d] AND crosses_below(rsi[1h], $rsi_low)` → exit rule `rsi[1h] > 60` → set a 2×ATR trailing stop → mark `rsi_low` as a parameter (range 20–40, step 5) → run on `QQQ, SPY, IWM` in per-symbol batch mode → compare the three results side by side.

**J3. Optimize safely (Raj).** From a strategy version → Optimize → pick the parameters and their ranges → objective `Sharpe` with constraints `max_drawdown < 25%` and `trades ≥ 30` → method TPE, 300 trials → validation: walk-forward, 5 anchored folds, 70/30 → run in the background → review the ranked table, the heatmap, the parameter-stability panel, and the overfitting badge (for example, "OOS Sharpe is 38% of IS Sharpe, likely overfit") → promote the most stable parameter set to a new strategy version.

**J4. Agent research loop.** Agent: `GET /v1/catalog` → `POST /v1/strategies:validate` with a draft spec → receives a `422` with `loc: rules.long_entry.all[1].right.param`, `code: unknown_parameter`, `hint: "declared parameters: fast, slow"` → fixes it → `POST /v1/backtests` with `wait=60` → receives the metrics summary JSON → `POST /v1/comparisons` against a baseline run → reports back to the user, citing run IDs that the user can open in the GUI.

**J5. History and reproducibility.** History → filter `strategy:"RSI MR*" AND sharpe>1 AND created>2026-10-01` → select 3 runs → Compare → "Re-run with current data", which creates a new run linked to the original, with a diff of the data snapshot → export the comparison as HTML. J6 below covers downloads.

**J6. Take results offline (Maya and Raj).** From a report, click Export → **Excel** to get a workbook with a Summary sheet (KPIs, an equity chart, assumptions) and a **Trade Log** sheet (a filterable Excel table with color-coded PnL), or **PDF** for a polished report to share, or **CSV (zip)** for the raw trades, equity, and fills to load into other tools.

---

## 3. System architecture

### 3.1 Component diagram (hosted beta)

```mermaid
flowchart TB
    subgraph Clients
        GUI["Web GUI (React SPA)"]
        SDK["Python SDK<br/>stratify.client"]
        MCP["MCP server stratify-mcp<br/>(runs on the agent's machine)"]
        AGENT["Coding agents / scripts"]
    end

    subgraph VM["Beta host: one VM, Docker Compose"]
        CADDY["Caddy<br/>TLS + reverse proxy"]
        subgraph APIC["api container (FastAPI, /v1)"]
            ROUTES["Routers: strategies, backtests,<br/>optimizations, results, exports,<br/>catalog, data, history, jobs"]
            AUTH["OIDC sessions · API keys · quotas ·<br/>idempotency · problem+json errors"]
            SPA["Static SPA bundle"]
        end
        subgraph WK["worker containers (N replicas)"]
            JOBS["Procrastinate workers:<br/>backtest · batch · optimization ·<br/>data_sync · export"]
            CORE["Core library: spec, catalog, compiler,<br/>EngineBackend → NautilusBackend,<br/>optimize, metrics, reports"]
        end
        PG[("Postgres<br/>metadata · history · job queue ·<br/>Optuna trials")]
        OBJ[("Object store (volume in beta, S3 later)<br/>results/*.csv · exports/*.xlsx|pdf ·<br/>bars/*.parquet")]
    end

    subgraph External
        IDP["OIDC: Google / GitHub"]
        DATA["Market data:<br/>yfinance (internal beta) →<br/>licensed vendor (external users)"]
        SENTRY["Error tracking (Sentry)"]
    end

    GUI --> CADDY
    SDK --> CADDY
    AGENT --> CADDY
    AGENT --> MCP --> CADDY
    CADDY --> APIC
    ROUTES --> AUTH
    AUTH --> IDP
    APIC --> PG
    APIC --> OBJ
    PG -->|LISTEN/NOTIFY| JOBS
    JOBS --> CORE
    CORE --> PG
    CORE --> OBJ
    CORE --> DATA
    APIC --> SENTRY
    WK --> SENTRY
```

The **core library has no web, queue, or storage dependencies**. It takes a `DataBundle` and returns results. The api and worker containers are thin shells around it, and so is the CLI. This is what lets the desktop app reuse it later (§3.5).

### 3.2 Data flow for one backtest

```mermaid
sequenceDiagram
    participant C as Client (GUI/API)
    participant A as API
    participant V as Spec validator
    participant Q as Postgres (jobs)
    participant W as Worker
    participant D as Data layer
    participant K as Compiler
    participant E as NautilusBackend
    participant M as Metrics
    participant S as Object store

    C->>A: POST /v1/backtests {strategy_version_id | inline spec, params, run_config}
    A->>V: validate(spec, params, run_config) + quota check
    V-->>A: ok / 422 problem+json
    A->>Q: insert run (status=queued) + enqueue job (same transaction)
    A-->>C: 202 {run_id, job_id} (or 200 with result if wait= and done)
    Q-->>W: NOTIFY → worker picks up job
    W->>D: load bars(symbols, timeframes, range+warmup, adjustment) → DataBundle + snapshot hash
    W->>K: compile(spec, params, bundle) → SignalPlan
    W->>E: run(SignalPlan, bundle, run_config) → EngineResult
    W->>M: compute(EngineResult, benchmark) → MetricSet
    W->>S: write trades.csv, equity.csv, fills.csv, orders.csv, metrics.csv, manifest.json
    W->>Q: run_results row + status=succeeded
    C->>A: GET /v1/runs/{id} (poll) or SSE /v1/jobs/{id}/events
```

Inserting the run row and enqueuing the job happen **in the same Postgres transaction**, so a job never exists without its run, and the reverse. This is a real benefit of a Postgres-backed queue.

### 3.3 Tech stack

| Layer | Choice | License | Justification |
|-------|--------|---------|---------------|
| Language / runtime | Python 3.12 today (NautilusTrader 1.231 requires `>=3.12,<3.15`); **3.13+ after the move to NautilusTrader 2.0**, which requires `>=3.13,<3.15` | PSF | Required. The repo is pinned to 3.12 until the 2.0 migration (§5.11). |
| Packaging / env | `uv` + `uv_build` (already in the repo); Docker images built from `uv.lock` | MIT/Apache | Fast and reproducible builds. |
| Simulation | NautilusTrader | LGPL-3.0 | See §5. |
| Numerics | NumPy, pandas, Polars, PyArrow, Numba (only where a library needs it) | BSD/MIT/Apache | Vectorized, C/Rust-backed. Polars handles ingestion, resampling, and CSV I/O. pandas is the interchange format for TA-Lib, empyrical, and quantstats. |
| Indicators | TA-Lib (binary wheels), pandas-ta-classic | BSD/MIT | Over 150 C-backed, causal indicators. |
| Metrics | empyrical-reloaded, quantstats, Nautilus `PortfolioAnalyzer` | Apache/LGPL | Library-provided metric formulas. |
| Optimization | Optuna 5 with `RDBStorage` on Postgres | MIT | Grid, random, TPE, CMA-ES, and NSGA-II. Storage is shared across worker containers. |
| API | FastAPI, Pydantic v2, Uvicorn | MIT/BSD | Generates OpenAPI and JSON Schema from typed models. |
| Database | **Postgres 17**, SQLAlchemy 2, Alembic | PostgreSQL/MIT | Multi-user, concurrent writes, full-text search, and it doubles as the job queue. |
| Job queue | **Procrastinate** | MIT | Postgres-backed, so there is no Redis. It supports transactional enqueue, retries, periodic tasks (nightly data sync), and cancelling or aborting running jobs. |
| Results storage | **CSV files** (results) and Parquet (market data cache, internal) behind an `ArtifactStore` interface: a local volume for the beta, S3-compatible storage later | — | CSV is familiar and opens in any spreadsheet (§7.5). |
| Auth | Authlib (OIDC with Google or GitHub), server-side sessions, API keys | BSD-3 | We never store passwords. |
| Formula parser | Lark | MIT | A grammar-based parser into our AST. There is no `eval`. |
| Calendars | exchange_calendars | Apache-2.0 | Session open and close times. |
| Frontend | React 19 + TypeScript + Vite; TanStack Query; react-querybuilder; dnd-kit; Lightweight Charts; Plotly.js; AG Grid Community | MIT/Apache | See below. |
| Reports | **Typst** (via the `typst` Python binding) for PDF; **XlsxWriter** for Excel; matplotlib for static SVG charts; Jinja2 for HTML | Apache/BSD/PSF | §11.5. Everything runs in-process in the worker, with no headless browser. |
| Edge | Caddy (automatic TLS, reverse proxy, compression) | Apache-2.0 | One small config file. |
| Observability | structlog, Sentry SDK, Prometheus metrics endpoint | MIT/Apache | §14.4 |
| MCP | `mcp` Python SDK | MIT | The official SDK. |
| Desktop shell (Phase 5) | pywebview (BSD-3) + PyInstaller (GPL-2.0 with bootloader exception) | BSD/GPL-exc | Native window, no Electron. |

**Why a web frontend.** The strategy builder is the hardest UX in the product. It needs nested AND/OR groups with drag-and-drop, operand pickers that know about indicator outputs and timeframes, inline validation, a live preview chart with signal markers, and two-way sync with a text formula editor. React has mature MIT-licensed components for each piece. Python-native frameworks (Streamlit's rerun model, NiceGUI, Reflex) would force us to build these from scratch. With hosted-first, a web frontend is also simply the natural choice. A further benefit is that **the SPA uses only the public API**, which guarantees GUI–API parity. *Rejected:* NiceGUI.

**Why hosted first (amendment v1.1).** A hosted beta gives the fastest feedback on the core and the user journeys. Testers only need a link, we ship fixes continuously, every run and error is visible to us (with consent), and we can skip installers, code signing, and cross-platform packaging until the product has proven itself. **The trade-offs**, all of which are addressed below: we now operate a multi-user service (authentication, tenant isolation, quotas, backups); market data licensing becomes urgent as soon as anyone outside the team signs in (§7.7); and the original local-first and offline requirement moves to the desktop phase.

### 3.4 Deployment and process model (hosted beta)

- **Topology:** one VM (about 8 vCPU / 32 GB to start) running Docker Compose: `caddy`, `api` (Uvicorn, 2–4 workers), `worker` (N replicas), and `postgres`. Results live on a mounted volume through the `LocalArtifactStore`. The **same compose file** runs locally for development. *Rejected:* Kubernetes (overkill for a beta) and serverless functions (backtests and optimizations are long, CPU-bound jobs that hit execution time limits).
- **Workers:** each worker container runs Procrastinate with **concurrency 1** for CPU-bound jobs, so one job uses one core. Optimization jobs additionally open a `ProcessPoolExecutor` sized by their quota (default 4 processes). Separate queues (`interactive`, `batch`, `optimization`, `data`, `exports`) keep a long optimization from blocking a quick backtest. Interactive jobs (single backtests, signal previews) have their own reserved worker.
- **Progress:** workers write progress to `jobs.progress` (throttled to about 2 updates per second) and `NOTIFY` a channel. The API relays these updates to clients over Server-Sent Events.
- **Cancellation:** queued jobs are cancelled directly. Running jobs are marked for abort, and the task checks `should_abort()` between symbols, folds, and trials. Backtest partial results are discarded. Optimization trials that already completed are kept.
- **Timeouts and recovery:** each queue has a hard per-job timeout (backtest 30 minutes, optimization 6 hours). Stale jobs whose worker died are detected by heartbeat and marked `interrupted`, and optimizations can be resumed (§6.6).
- **Backups:** nightly `pg_dump` plus a sync of the result volume to off-site object storage. A restore is rehearsed once before external testers join.
- **Quotas (from day one):** per user, at most 2 concurrent jobs, 2,000 trials per optimization, 100 symbols per batch, and a daily compute budget in CPU-minutes. These are enforced by the `Entitlements` service at the API boundary and again in workers.

### 3.5 Evolution path (no rewrite)

| Future capability | Seam that already exists | What gets added |
|-------------------|--------------------------|-----------------|
| **Public SaaS launch** | Multi-user from day one (`owner_id` everywhere, OIDC, quotas, API keys, rate-limit hook) | Licensed market data (§7.7), billing (Stripe) behind `Entitlements`, S3 `ArtifactStore`, managed Postgres, more worker VMs (Procrastinate workers scale horizontally with no change), a WAF, and a security review. |
| **Teams / sharing** | Resources are owned by `owner_id`, and the repository layer enforces scoping | `workspaces` and membership tables. `owner_id` becomes the workspace ID. Read-only share links for reports. |
| **Desktop app (offline, local-first)** | Core has no web or queue dependencies. `JobQueue`, `ArtifactStore`, `SearchBackend`, and `Settings` are interfaces. The SQLAlchemy models avoid Postgres-only features outside isolated modules. | SQLite repositories (Alembic migrations tested on both databases from Phase 1), an in-process `JobQueue` (ProcessPool + SQLite), `LocalArtifactStore` in the platform data directory, offline data cache, bring-your-own-key data providers, installers, and LGPL bundling compliance (§5.3). |
| **Subscription gating** | The `Entitlements` service is checked at API boundaries and in workers | Plan definitions (trials per day, universe size, export formats, intraday data). |
| **Public API exposure** | `/v1` versioning, API keys with scopes, idempotency, problem+json, rate-limit headers | Per-key quotas, an API usage dashboard, and published SDK and MCP packages. |
| **AI strategy assistant (future, not scheduled)** | Everything an assistant needs already exists as API primitives: the JSON Schema and catalog (to draft specs), `strategies:validate` with node-level errors (to self-correct), `preview-signals` (to show what a rule does), the structured report JSON with `assumptions`, `warnings`, and `overfit_assessment` (to explain results), and the MCP tool set. | A chat panel in the builder and report screens, backed by an LLM calling the same API with the user's permissions. It **proposes** spec changes as a reviewable diff, which the user accepts; it never saves silently. Explanations are grounded in the run's report JSON and the assumptions tab, and they carry the not-financial-advice framing. Needs a prompt and evaluation suite, cost controls through `Entitlements`, and a privacy note on what is sent to the model provider. See §15 for status. |

---

## 4. Strategy spec (SSS v1)

The **Stratify Strategy Spec (SSS)** is the contract between the GUI, the API, the optimizer, and the engine adapter. It is a JSON document defined by Pydantic v2 models in `stratify.spec`. Those models also export the canonical JSON Schema, served at `GET /v1/schemas/strategy/1`. The spec describes **what the strategy does**. **Where and how it is tested** (symbols, dates, capital, costs) belongs to a separate `RunConfig` (§4.8), so one strategy version can run under many configurations.

### 4.1 Design rules

1. **Declarative and closed.** The spec can express only causal operations from a whitelisted catalog. There is no code, no `eval`, no negative shift, and no centered window.
2. **Every number can be a parameter.** Any numeric or enum slot accepts a literal or `{"param": "<name>"}`.
3. **Explicit timeframes.** Every series reference resolves to a timeframe, defaulting to `data.base_timeframe`. Cross-timeframe references are explicit and are aligned by `available_at` (§5.6).
4. **Stable IDs.** Indicators and rule nodes have stable `id`s, so the GUI can round-trip specs and error messages can point to exact nodes.
5. **Versioned.** `spec_version` uses semver. Minor versions are additive. A major version comes with a registered migration function. The stored spec is immutable once saved as a version.
6. **Canonical form.** `canonicalize(spec)` sorts keys and fills defaults explicitly, and is then hashed (SHA-256) into `spec_hash`. Two specs with the same canonical form are the same strategy.

### 4.2 Top-level structure

```jsonc
{
  "spec_version": "1.0",
  "kind": "strategy",
  "metadata": {
    "name": "string (1–120)",
    "description": "markdown, optional",
    "tags": ["string"],
    "preset_id": "optional: preset this was cloned from"
  },
  "parameters": { "<name>": ParameterDef },           // §4.3
  "parameter_constraints": [ ConstraintExpr ],         // e.g. "fast < slow"
  "data": {
    "base_timeframe": "1d",                            // the clock the strategy decides on
    "extra_timeframes": ["1w"],                        // optional; inferred from references if omitted
    "price_adjustment": "total_return",                // total_return | split_only | raw (§7.4)
    "warmup_bars": "auto"                              // auto = max lookback across the indicator graph
  },
  "universe": {                                        // optional; RunConfig can override symbols
    "mode": "per_symbol",                              // per_symbol (independent runs) | portfolio (shared cash)
    "symbols": ["SPY"]
  },
  "indicators": [ IndicatorNode ],                     // §4.4
  "series": [ DerivedSeriesNode ],                     // §4.5: arithmetic/rolling compositions
  "rules": {                                           // §4.6: each is a ConditionNode or null
    "long_entry": ConditionNode,
    "long_exit": ConditionNode,
    "short_entry": ConditionNode,
    "short_exit": ConditionNode
  },
  "risk": RiskSpec,                                    // §4.7
  "sizing": SizingSpec,                                // §4.7
  "portfolio": PortfolioSpec                           // §4.7; only meaningful in portfolio mode
}
```

### 4.3 Parameters

```jsonc
"parameters": {
  "fast":   { "type": "int",    "default": 20,   "min": 2,   "max": 200, "step": 1,    "label": "Fast MA length", "group": "Trend" },
  "slow":   { "type": "int",    "default": 50,   "min": 5,   "max": 400, "step": 5 },
  "sl_pct": { "type": "float",  "default": 0.05, "min": 0.005, "max": 0.2, "step": 0.005, "scale": "linear", "unit": "fraction" },
  "ma":     { "type": "choice", "default": "EMA", "choices": ["SMA", "EMA", "WMA"] },
  "use_filter": { "type": "bool", "default": true }
}
```

| Field | Rule |
|-------|------|
| `type` | `int`, `float`, `bool`, or `choice`. |
| `default` | Required. It must satisfy min, max, and step (the `step` grid is anchored at `min`). |
| `min`, `max`, `step` | Required for `int` and `float`. They drive GUI sliders, API validation, and the optimization search space. `step` is optional for floats; without it, the parameter is continuous for TPE and gets 10 grid points for grid search. |
| `scale` | `linear` (default) or `log`. Log scale is passed to Optuna as `log=True`. |
| `optimize` | Default `true`. Set it to `false` to pin a parameter so optimizers skip it. |
| `parameter_constraints` | A list of formula strings over parameter names only, e.g. `"fast < slow"` or `"sl_pct * 2 <= tp_pct"`. They are enforced at validation time, and optimizer trials that violate them are pruned before running. |

Parameter references can appear anywhere a scalar is allowed: `{"param": "fast"}`. In formula strings, the syntax is `$fast`.

### 4.4 Indicator nodes

```jsonc
{ "id": "ema_trend", "fn": "EMA", "timeframe": "1d",
  "inputs": { "source": "close" },
  "params": { "length": { "param": "trend_len" } } }

{ "id": "bb", "fn": "BBANDS", "inputs": { "source": "close" },
  "params": { "length": 20, "std_up": 2.0, "std_dn": 2.0 } }        // multi-output: bb.upper, bb.middle, bb.lower

{ "id": "rsi_h1", "fn": "RSI", "timeframe": "1h", "inputs": { "source": "close" }, "params": { "length": 14 } }

{ "id": "atr", "fn": "ATR", "inputs": {}, "params": { "length": 14 } }   // uses high/low/close implicitly
```

- `fn` must exist in the **indicator catalog** (`GET /v1/catalog/indicators`). Each catalog entry declares its inputs (`close`, or `high`/`low`/`close`, and so on), its parameters with types and ranges, its **outputs** (for example `macd`, `signal`, `hist`), its warm-up formula (for example `length - 1`), its backing library function (for example `talib.EMA`), and a description.
- `inputs.source` can be a price field (`open`, `high`, `low`, `close`, `volume`, `hl2`, `hlc3`, `ohlc4`), another indicator output (`"ind:bb.middle"`), or a derived series (`"series:spread"`). This allows chaining, such as an RSI of an OBV.
- Indicators compute **on their own timeframe's bars**. A `1d` RSI is computed from daily bars, not from base bars.
- **Catalog v1 (about 60 indicators, prioritized).** *Trend:* SMA, EMA, WMA, DEMA, TEMA, KAMA, HMA, VWMA, MACD, ADX/DI±, Aroon, PSAR, Supertrend, Ichimoku, linear-regression slope. *Momentum:* RSI, Stoch, StochRSI, CCI, ROC, MOM, Williams %R, MFI, TSI, Ultimate Oscillator. *Volatility:* ATR, NATR, Bollinger Bands, Keltner, Donchian, StdDev, Historical Volatility, Chaikin Volatility. *Volume:* OBV, AD, ADOSC, CMF, VWAP (session-anchored, intraday only), volume SMA, relative volume. *Price / statistics:* highest/lowest (rolling max/min), pivot points (prior period), z-score, percent rank, returns, log returns, gap. Backing: TA-Lib where available, otherwise pandas-ta-classic. Each indicator must pass the causality test (§12.3) before it enters the catalog.

### 4.5 Derived series

Derived series let users build "custom indicators" declaratively, with no code:

```jsonc
"series": [
  { "id": "spread",  "formula": "ema(close, $fast) - ema(close, $slow)" },
  { "id": "z",       "formula": "zscore(spread, 50)" },
  { "id": "range_pct", "formula": "(high - low) / close" },
  { "id": "breakout_level", "formula": "highest(high, 20)[1]" }    // [k] = value k bars ago, k >= 0
]
```

The **formula language** is a small, pure, typed expression grammar. It is parsed by Lark into the same AST the GUI produces. The GUI's "Formula" tab and its visual builder edit the same nodes.

| Element | Syntax |
|---------|--------|
| Series references | `close`, `ema_trend`, `bb.upper`, `rsi_h1`, `close@1w` (field on another timeframe) |
| Lookback | `x[k]`, where `k` is a non-negative integer literal or parameter. **Negative `k` is a parse error.** |
| Arithmetic | `+ - * / ** abs() min() max() log() sqrt() sign() clip(x,lo,hi)` |
| Rolling (trailing only) | `sma ema wma highest lowest sum stdev zscore pct_rank roc slope(x, n)` |
| Indicator calls | any catalog function, e.g. `rsi(close, 14)`; these compile to anonymous indicator nodes |
| Logic (in conditions) | `and or not`, comparisons, `crosses_above(a,b)`, `crosses_below(a,b)`, `rising(x,n)`, `falling(x,n)`, `between(x,lo,hi)`, `held(cond, n)` (true for the last n bars), `since(cond) < n` |
| Parameters | `$name` |

Division by zero yields NaN. NaN in any comparison yields `false`, so a warm-up period never triggers signals. This rule is documented and tested.

### 4.6 Condition trees (rules)

```jsonc
// Group node
{ "id": "n1", "all": [ ConditionNode, ... ] }         // AND
{ "id": "n2", "any": [ ConditionNode, ... ] }         // OR
{ "id": "n3", "not": ConditionNode }

// Leaf nodes
{ "id": "c1", "op": "crosses_above", "left": Operand, "right": Operand }
{ "id": "c2", "op": "gt",  "left": Operand, "right": Operand }     // gt gte lt lte eq neq
{ "id": "c3", "op": "between", "value": Operand, "low": Operand, "high": Operand }
{ "id": "c4", "op": "rising", "value": Operand, "bars": 3 }
{ "id": "c5", "op": "held", "cond": ConditionNode, "bars": 5 }
{ "id": "c6", "formula": "close > bb.upper and volume > 1.5 * sma(volume, 20)" }   // formula leaf

// Operand
{ "ind": "bb", "output": "upper", "shift": 0 }         // shift >= 0 (schema-enforced minimum: 0)
{ "price": "close", "timeframe": "1w", "shift": 1 }
{ "series": "spread" }
{ "const": 30 }
{ "param": "rsi_low" }
```

**Rule semantics (documented in the UI as well):**

- Rules are evaluated **at the close of each base-timeframe bar**, using only data whose `available_at` is at or before that bar's close.
- Exit rules are evaluated before entry rules. If `long_exit` and `short_entry` are both true, the position reverses, but only if `risk.allow_reversal` is true. Otherwise the position just exits.
- An entry signal while a position is already open in the same direction is ignored unless `sizing.pyramiding > 0`. The default is `0`.
- `rules.short_*` require `risk.allow_short: true`. This gives a clear validation error instead of silently ignoring short rules.

### 4.7 Risk, sizing, and portfolio

```jsonc
"risk": {
  "allow_short": false,
  "allow_reversal": false,
  "stop_loss":     { "type": "percent", "value": { "param": "sl_pct" } },      // percent | atr | price_series | none
  "take_profit":   { "type": "atr", "multiple": 3.0, "atr_ind": "atr" },
  "trailing_stop": { "type": "percent", "value": 0.08 },                       // percent | atr
  "max_bars_in_trade": null,
  "exit_on_last_bar": true
},
"sizing": {
  "method": "percent_equity",                    // percent_equity | fixed_cash | fixed_units | risk_per_trade | volatility_target
  "value": 0.95,
  "risk_per_trade": null,                        // e.g. 0.01 = 1% of equity at risk to stop (requires a stop)
  "vol_target_annual": null,                     // e.g. 0.15 (uses a stdev lookback; see catalog)
  "pyramiding": 0,
  "round_lot": 1,                                // whole shares by default; set 0 for fractional
  "max_position_pct": 1.0
},
"portfolio": {                                   // universe.mode == "portfolio" only
  "max_positions": 5,
  "allocation": "equal_weight",                  // equal_weight | signal_rank | inverse_volatility
  "rank_by": { "formula": "roc(close, 126)" },   // cross-sectional rank among symbols with an entry signal
  "rank_order": "desc",
  "rebalance": "on_signal",                      // on_signal | weekly | monthly | quarterly
  "max_gross_exposure": 1.0,
  "max_sector_weight": null                      // later: needs sector metadata
}
```

Stops and targets **are submitted as native engine orders** (a bracket of stop-market, limit, and trailing-stop-market orders, linked OCO). The engine therefore decides how they fill within a bar (§5.5). Stratify never checks whether "price touched the stop" itself.

### 4.8 RunConfig (separate from the strategy)

```jsonc
{
  "symbols": ["SPY"],                 // overrides universe.symbols; or "universe": "sp500_current" (named list)
  "start": "2010-01-01", "end": "2026-10-31",
  "base_timeframe": null,             // null = use spec's
  "initial_capital": 100000, "currency": "USD",
  "benchmark": "SPY",
  "costs": {
    "commission": { "model": "per_share", "rate": 0.005, "min": 1.0, "max_pct": 0.01 },  // per_share | percent | fixed | none
    "slippage_bps": 5,                // applied via the engine fill model (§5.4)
    "spread_bps": 0                   // half-spread charged on each side
  },
  "fill_timing": "next_open",         // next_open (default) | on_close (§5.5)
  "account": "cash",                  // cash | margin (margin required for shorts)
  "margin": { "initial": 0.5, "maintenance": 0.25, "short_borrow_bps_annual": 0 },
  "seed": 42,
  "data_snapshot": "latest"           // or a snapshot id for exact reproduction
}
```

### 4.9 Example A: SMA crossover with optimization ranges

```json
{
  "spec_version": "1.0",
  "kind": "strategy",
  "metadata": { "name": "SMA Crossover", "tags": ["trend", "preset"], "preset_id": "sma_crossover" },
  "parameters": {
    "fast":   { "type": "int",   "default": 20,  "min": 5,  "max": 100, "step": 5 },
    "slow":   { "type": "int",   "default": 100, "min": 20, "max": 300, "step": 10 },
    "sl_pct": { "type": "float", "default": 0.10, "min": 0.02, "max": 0.20, "step": 0.01 }
  },
  "parameter_constraints": ["fast < slow"],
  "data": { "base_timeframe": "1d", "price_adjustment": "total_return", "warmup_bars": "auto" },
  "indicators": [
    { "id": "sma_fast", "fn": "SMA", "inputs": { "source": "close" }, "params": { "length": { "param": "fast" } } },
    { "id": "sma_slow", "fn": "SMA", "inputs": { "source": "close" }, "params": { "length": { "param": "slow" } } }
  ],
  "rules": {
    "long_entry": { "id": "e1", "op": "crosses_above", "left": { "ind": "sma_fast" }, "right": { "ind": "sma_slow" } },
    "long_exit":  { "id": "x1", "op": "crosses_below", "left": { "ind": "sma_fast" }, "right": { "ind": "sma_slow" } }
  },
  "risk":   { "allow_short": false, "stop_loss": { "type": "percent", "value": { "param": "sl_pct" } } },
  "sizing": { "method": "percent_equity", "value": 0.95 }
}
```

### 4.10 Example B: multi-timeframe (daily trend filter, 1h entry)

```json
{
  "spec_version": "1.0",
  "kind": "strategy",
  "metadata": { "name": "Daily Trend + Hourly RSI Pullback" },
  "parameters": {
    "trend_len": { "type": "int", "default": 50, "min": 20, "max": 200, "step": 10 },
    "rsi_low":   { "type": "int", "default": 30, "min": 15, "max": 40,  "step": 5 },
    "rsi_exit":  { "type": "int", "default": 60, "min": 50, "max": 80,  "step": 5 },
    "atr_mult":  { "type": "float", "default": 2.0, "min": 1.0, "max": 4.0, "step": 0.5 }
  },
  "data": { "base_timeframe": "1h", "extra_timeframes": ["1d"], "price_adjustment": "split_only" },
  "indicators": [
    { "id": "ema_d",  "fn": "EMA", "timeframe": "1d", "inputs": { "source": "close" }, "params": { "length": { "param": "trend_len" } } },
    { "id": "rsi_h",  "fn": "RSI", "timeframe": "1h", "inputs": { "source": "close" }, "params": { "length": 14 } },
    { "id": "atr_h",  "fn": "ATR", "timeframe": "1h", "inputs": {}, "params": { "length": 14 } }
  ],
  "rules": {
    "long_entry": { "id": "e", "all": [
      { "id": "e1", "op": "gt", "left": { "price": "close", "timeframe": "1d" }, "right": { "ind": "ema_d" } },
      { "id": "e2", "op": "crosses_below", "left": { "ind": "rsi_h" }, "right": { "param": "rsi_low" } }
    ]},
    "long_exit": { "id": "x", "op": "gt", "left": { "ind": "rsi_h" }, "right": { "param": "rsi_exit" } }
  },
  "risk": { "trailing_stop": { "type": "atr", "multiple": { "param": "atr_mult" }, "atr_ind": "atr_h" } },
  "sizing": { "method": "risk_per_trade", "risk_per_trade": 0.01, "round_lot": 1 }
}
```

`close@1d` and `ema_d` are **the last fully closed daily bar's values** at each hourly close. Today's partial daily bar is never visible (§5.6).

### 4.11 Example C: multi-asset rotation portfolio

```json
{
  "spec_version": "1.0",
  "kind": "strategy",
  "metadata": { "name": "Dual-Momentum ETF Rotation" },
  "parameters": {
    "lookback": { "type": "int", "default": 126, "min": 21, "max": 252, "step": 21 },
    "top_n":    { "type": "int", "default": 2,   "min": 1,  "max": 4,   "step": 1 }
  },
  "data": { "base_timeframe": "1d", "price_adjustment": "total_return" },
  "universe": { "mode": "portfolio", "symbols": ["SPY", "EFA", "EEM", "TLT", "GLD", "IEF"] },
  "series": [ { "id": "mom", "formula": "roc(close, $lookback)" } ],
  "rules": {
    "long_entry": { "id": "e", "formula": "mom > 0" },
    "long_exit":  { "id": "x", "formula": "mom <= 0" }
  },
  "sizing": { "method": "percent_equity", "value": 1.0, "round_lot": 1 },
  "portfolio": {
    "max_positions": { "param": "top_n" },
    "allocation": "equal_weight",
    "rank_by": { "formula": "mom" },
    "rank_order": "desc",
    "rebalance": "monthly"
  }
}
```

In portfolio mode, the compiler aligns all symbols on a **common session calendar without forward-filling into the future** (§5.8). On each rebalance bar, the engine runtime ranks the symbols whose `long_entry` is true, holds the top `top_n` at equal weight, and exits positions that fell out of the selection.

### 4.12 Extending the spec safely

| Extension | Mechanism | Safety |
|-----------|-----------|--------|
| Custom indicator (declarative) | `series` formulas built from catalog primitives | Causal by grammar. No code runs. |
| Custom indicator (Python plugin) | Package entry point `stratify.indicators`. A function `(inputs: dict[str, np.ndarray], **params) -> np.ndarray \| dict[str, np.ndarray]` plus a manifest (inputs, params, outputs, warm-up) | **Local mode only.** Auto-verified on load by the causality harness (truncation test on random data) and rejected if it fails. Disabled in hosted mode until there is a sandbox (§13). The spec references the plugin as `"fn": "plugin:<pkg>.<name>@<version>"` and records the plugin hash in the run manifest. |
| New operators / sizing methods | Added to the core catalog in a minor spec version | Code-reviewed, with golden tests. |
| Arbitrary logic | **Not supported.** Users who outgrow the spec can export it to a standalone NautilusTrader strategy file (Phase 3), as an exit to code. | Keeps the spec analyzable. |

### 4.13 Presets

Presets live in the repository as `src/stratify/presets/<id>/` folders. Each folder contains `spec.json`, `tutorial.md` (step-by-step explanation with screenshots of the builder state), `defaults.runconfig.json`, and `golden/` (expected results; §12.5). They are **read-only** and versioned with the app.

| Preset | Teaches |
|--------|---------|
| Buy & Hold (benchmark) | Minimal spec, sizing, benchmark comparison |
| SMA Crossover | Indicators, crossovers, parameters, stop-loss |
| RSI Mean Reversion | Thresholds, exits, `held()`, long-only vs. long/short |
| Bollinger Breakout | Multi-output indicators, volume confirmation formula |
| MACD Trend | Multi-output indicators, signal line, trailing stop |
| Donchian Turtle (simplified) | `highest()[1]`, ATR sizing (`risk_per_trade`) |
| Daily-Trend / Hourly-Entry | Multi-timeframe (Example B) |
| Dual-Momentum Rotation | Portfolio mode, ranking, rebalancing (Example C) |

**Clone flow.** In the Preset Gallery card, clicking "Use this preset" calls `POST /v1/strategies` with `{"from_preset": "sma_crossover"}`. This creates a user strategy with version 1, a copy of the spec, and `metadata.preset_id` set. The builder opens with the tutorial in a side panel, and each tutorial step highlights the matching builder node by `id`.

---

## 5. Engine selection and integration

### 5.1 Research method

All maintenance and license data below was **checked on 2026-11-01**. Sources were the GitHub API (repo license SPDX id, last push, open issues, latest release), PyPI JSON (latest version and upload date, license metadata), the projects' LICENSE files, and their documentation. Exact URLs are in Appendix A. "Open issues" counts include PRs, as the GitHub API reports them.

### 5.2 Backtesting engines compared

| Library | License (commercial use?) | Maintenance (as of 2026-11-01) | Look-ahead safeguards | Execution realism | Multi-asset / multi-TF | Parameter sweeps | Performance | Declarative-spec fit | Metrics / reporting |
|---------|---------------------------|--------------------------------|-----------------------|-------------------|------------------------|------------------|-------------|----------------------|---------------------|
| **NautilusTrader** | **LGPL-3.0-or-later.** ✅ Commercial and closed-source use is allowed if used as an unmodified library, with notices shipped and the user able to replace the library (§5.3). No network clause. | **Very active.** Pushed today. v1.231.0 released 2026-08-02. **v2.0.0rc8 released 2026-10-29** (major release imminent). 31k★, 137 open. | Event-driven. Bars must carry `ts_init` at **bar close** (documented). `on_bar(N)` fires only after bar N's OHLC is processed. Orders submitted from `on_bar` cannot fill inside bar N's past path. | **Highest of all candidates.** Real matching engine. Market, limit, stop, stop-limit, trailing-stop, and bracket/OCO/OTO orders. Fill models (probabilistic one-tick slippage, synthetic L2 depth, custom Python fill models). Maker/taker and fixed fee models. Cash and margin accounts. Latency models. Deterministic with `random_seed`. | ✅ Multi-instrument, multi-venue, multi-currency. Multiple bar types per instrument, and the most granular bar type drives execution. | ⚠️ Event-driven, so each trial is a full simulation. `BacktestEngine.reset()` lets data be loaded once and reused across runs in a process. Fine for hundreds to thousands of trials with multiprocessing; not for millions. | Rust core; fast for an event-driven engine (we have not benchmarked it; Phase 0 measures trials per second). | ✅ Good. A single generic `Strategy` subclass driven by a precompiled signal plan maps cleanly. Native bracket orders map directly to our `risk` block. | `PortfolioAnalyzer`: returns- and PnL-based stats (Sharpe, Sortino, profit factor, win rate, expectancy, avg win/loss, max drawdown, and more). Fills, positions, and account reports as DataFrames. Tearsheet visualization. |
| **vectorbt** (open-source) | ❌ **Apache-2.0 + Commons Clause.** Forbids selling a product "whose value derives, entirely or substantially, from the functionality of the Software". That describes Stratify. | Active. v1.2.0 released 2026-10-19. 9.6k★. | Vectorized. Correct only if the user shifts signals properly. Look-ahead is easy to introduce by mistake (fill at `close` of the signal bar is the default). | Good: fees, fixed fees, slippage, SL/TP/trailing stops via `from_signals`, cash sharing, partial sizing. No order book. | ✅ Multi-asset with cash sharing. MTF is manual (resample + align). | ✅✅ **Best in class.** Broadcasts thousands of parameter combinations in one vectorized call. | Numba, extremely fast. | ✅ Very good (signal arrays). | Rich built-in stats and plots. |
| **Zipline-reloaded** | ✅ Apache-2.0 | Active. 3.2.1 released 2026-10-25. 2k★, 5 open. | Strong. Pipeline API computes factors on data up to the previous close. Orders fill on the next bar. | Good: slippage models (volume share, fixed basis points), commission models (per-share, per-trade, per-dollar). Stop and limit orders. No native trailing stop or bracket orders. | US-equity and calendar-centric. Daily and minute only, no arbitrary intraday frequencies. MTF limited. | ⚠️ Slow per run (Python event loop). Heavy setup (data bundles). | Slow. | ⚠️ Medium. Bundle ingestion and calendar coupling add friction. | Integrates with pyfolio-reloaded. |
| **bt** | ✅ MIT | Active. v1.4.1 released 2026-10-10. 3k★. | Algo stacks run on the current date's data. The user must lag signals. | Portfolio rebalancing focus. Commissions via a function. **No intrabar stops, no order types.** | ✅ Multi-asset portfolios, ✗ MTF. | ⚠️ Moderate. | pandas, moderate. | ✅ for allocation strategies, ✗ for signal and stop strategies. | Good portfolio stats via `ffn`. |
| **backtesting.py** | ❌ **AGPL-3.0.** Network use or distribution triggers source disclosure of the whole product. | Active. 0.6.6 released 2026-07-22. 9.2k★. | Event-like `next()`. Indicators via `self.I` are revealed progressively. | Commission, spread, SL/TP, trailing via helpers. Single instrument only. | ✗ Single asset. MTF via a `resample_apply` helper. | Built-in grid and SAMBO optimizer. | Moderate. | ✅ Good. | Good stats and Bokeh plots. |
| **Backtrader** | ❌ **GPL-3.0**, and ⚠️ effectively **unmaintained**. Last PyPI release 2023-04-19, last push 2024-08. | Stale. | Event-driven, mature semantics. | Good: many order types, brokers, commission schemes. | ✅ Multi-data, resampling and replay for MTF. | Slow (pure Python). | Slow. | ✅ Good. | Analyzers. |
| **QuantConnect LEAN** | ✅ Apache-2.0 | Very active (C# engine, Python algorithms via pythonnet). | Strong (event-driven, institutional design). | Excellent. | ✅✅ | Has its own optimizer. Local runs are heavy. | Fast core, heavy runtime (.NET, Docker for local CLI). | ⚠️ Poor for an embedded Python library. It wants to own the process, data format, and project structure. | Rich. |
| **Lumibot** | ❌ GPL-3.0 | Active. | Event-driven. | Broker-oriented. | ✅ | Slow. | Slow. | Medium. | Basic. |
| **Qlib** (Microsoft) | ✅ MIT | Active. v0.9.8 released 2026-10-08. | Designed for ML factor research. | Portfolio-level execution simulation. | Equities focus. | Research workflows. | Fast. | ✗ Not a rule-based strategy engine. | ML-focused. |
| **hftbacktest** | ✅ MIT | Moderate. Last push 2025-12. | Tick and L2/L3 level. | HFT queue-position modeling. | Tick only. | ✗ | Rust, fast. | ✗ Wrong abstraction level. | Minimal. |

**Newer projects found** (searched 2026-11-01): a handful of small MIT "vectorized backtester" repositories (for example Viprasol-Tech/backtesting-python) and blog-announced projects with no repository yet. None has the adoption, test history, or maintenance track record required by §4's correctness mandate. **Not considered further.**

### 5.3 License gate

**Hard filter.** Any dependency that ships with Stratify (in a wheel, installer, Docker image, or hosted service) must be MIT, BSD, Apache-2.0, ISC, MPL-2.0, PSF, or LGPL used as an unmodified dynamically imported library. The following are rejected: GPL (without exceptions), AGPL, Commons Clause, SSPL, BUSL, and any non-commercial or "personal use" license. **Enforcement:** a CI job runs `pip-licenses --format=json` against the production dependency set and fails on any license not in the allow-list. Exceptions go in `licenses/ALLOWLIST.md`, each with a written justification.

**LGPL-3.0 compliance plan for NautilusTrader:**
1. Use it **unmodified**, imported from its own wheel. If we ever need a patch, we upstream it, or publish our fork's source.
2. Ship its LICENSE and notices in `THIRD_PARTY_LICENSES` and in the app's About screen.
3. Users must be able to replace the library. For `pip`, `uv`, and Docker installs this is inherent. For the PyInstaller desktop build, use **one-folder mode**, keep `nautilus_trader` as a separate on-disk package (not inside the PYZ archive), and document how to replace it.
4. **Hosted (our first release mode):** LGPL has no network-use clause, so running NautilusTrader server-side creates no source obligations. Items 1–3 matter only when the desktop app ships (Phase 5). `psycopg` (LGPL-3.0, required by Procrastinate) is handled the same way.
5. ⚠️ **Get a lawyer's review before the first paid release.** The project's license is listed as LGPL-3.0-or-later on PyPI, but some Rust crates appear with other licenses on crates.io. We use only the Python wheel and must confirm the license of the code bundled inside it.

**Test-only dependencies** (vectorbt with Commons Clause, backtesting.py with AGPL) are allowed **only** in the `dev` dependency group, are never imported from `src/stratify`, and are never shipped. Commons Clause restricts *selling*, and internal regression testing is not selling. AGPL obligations trigger on distribution or network service, which also does not apply to internal tests. A CI import-linter rule enforces that `stratify.*` never imports them. Also include this in the legal review.

### 5.4 Supporting libraries compared

| Library | Role | License | Maintenance (2026-11-01) | Verdict |
|---------|------|---------|--------------------------|---------|
| **TA-Lib** (Python wrapper + C library) | Indicators | ✅ BSD-2 (wrapper), BSD-3 (C library) | Active. 0.8.3 released 2026-10-28. **Binary wheels** for macOS, Linux, and Windows, so installing the C library is no longer needed. | **Primary indicator backend.** C-backed, about 150 functions, causal by design (each output uses only past inputs). |
| **pandas-ta** (twopirllc) | Indicators | (MIT historically) | ⚠️ The GitHub repository returns **404** today. Last PyPI release 0.4.71b0 on 2025-09-14. The author had announced archival unless funded by 2026-07-01. | **Rejected.** |
| **pandas-ta-classic** | Indicators | ✅ MIT | Active community fork. 0.9.0 released 2026-10-28. | **Secondary backend** for Supertrend, Ichimoku, Keltner, VWAP, and similar. Each function is admitted to the catalog only after passing the causality test. |
| **ta** (bukosabino) | Indicators | ✅ MIT | Last release 0.11.0 (2023-11). Stale. | Rejected. |
| **NautilusTrader indicators** | Indicators (streaming) | LGPL | As above | Not used for spec indicators (smaller catalog). Used only for internal checks. |
| **empyrical-reloaded** | Return metrics | ✅ Apache-2.0 | Active. 0.7.1 released 2026-10-26. (The original `quantopian/empyrical` has had no release since 2020.) | **Canonical return metrics** (§11). |
| **pyfolio-reloaded** | Tearsheets | ✅ Apache-2.0 | Active. 0.10.1 released 2026-10-25. | Optional. Its round-trip analysis could help later. Not needed for the MVP. |
| **quantstats** | Metrics + HTML tearsheet | ✅ Apache-2.0 | Active. 0.0.86 released 2026-09-27 (still 0.0.x, API churn risk). | **Cross-check oracle for metrics** and an optional "full tearsheet" export. Not canonical. |
| **Optuna** | Optimization | ✅ MIT | Active. v5.0.0 released 2026-09-07. | **Chosen** (§6). |
| **scikit-optimize** | Bayesian optimization | BSD | Last release 2024-06. Stale. | Rejected. |
| **Nevergrad** | Derivative-free optimization | MIT | Last release 2025-04. | Rejected (Optuna covers the need). |

### 5.5 Decision: NautilusTrader as the primary engine

**Why NautilusTrader:**
1. **The license allows commercialization.** It is the only engine that combines a commercial-compatible license, active maintenance, *and* a realistic execution model. (Zipline-reloaded, bt, and LEAN also have compatible licenses but fail on other criteria.)
2. **Correctness is designed in.** Bar timestamps at close, `on_bar` called after the bar's OHLC sweep, a real matching engine, native stop, trailing, and bracket orders, and cash and margin enforcement by the account model. Native orders cover our whole `risk` block, so **we never simulate a stop ourselves**.
3. **It matches the spec well.** One generic strategy class reads a precompiled signal plan and translates it into native orders. Multi-asset and multi-currency are native.
4. **Maintenance and longevity.** Very active, with a commercial company behind it (Nautech Systems), and used for live trading, so execution semantics receive real-world scrutiny.
5. **Room to grow.** Tick and quote data, L2 books, crypto and FX venues, and a path from backtest to paper or live trading if ever wanted.

**Costs we accept:**
- **API churn.** v2.0 is at release candidate stage, and the 1.x line had frequent breaking changes. *Mitigation:* pin an exact version, keep all imports inside `stratify.engine.nautilus` (an import-linter contract), cover it with golden tests, and upgrade deliberately. **The first working version pins 1.231.0. Migrate to v2.0 once it is released (see §5.11 for why, and for what the migration involves).**
- **Sweep speed.** Each trial is an event-driven simulation. *Mitigation:* precompute indicators and signals vectorized, load data once per worker with `engine.reset()` between trials, parallelize across processes, and prefer TPE over exhaustive grids. Speed is not a primary requirement.
- **No native next-bar-open fill mode** (documented gap, below).

**Rejected alternatives in brief:**
- **vectorbt** would be the best technical fit for sweeps, but the Commons Clause makes it a non-starter for a product we sell. It is kept as a **test oracle**.
- **Zipline-reloaded** is the runner-up for the "second production backend". It is held back by daily and minute only data, no trailing or bracket orders, and bundle and calendar friction.
- **backtesting.py** is AGPL and single-asset. **Backtrader** is GPL and stale. **LEAN** is too heavy to embed. **bt** has no order-level execution.

#### Execution model assumptions (inherited from NautilusTrader and our configuration; shown on every report)

| Topic | Assumption |
|-------|------------|
| Decision time | Rules are evaluated in `on_bar(N)`, after bar N has closed. Only data with `available_at ≤ close(N)` is visible. |
| Fill timing (`fill_timing: on_close`) | A market order submitted in `on_bar(N)` settles **against the book at bar N's close**. This is the engine's native behavior, equivalent to a market-on-close assumption. It is slightly optimistic: in reality you cannot observe the close and trade at it. |
| Fill timing (`fill_timing: next_open`, **default**) | The order settles at the **open of bar N+1**. ⚠️ **NautilusTrader has no native next-bar-open mode** (its docs say so explicitly). Planned mechanism: a `StaticLatencyModel` delays the order, and our data plumbing emits a quote tick at bar N+1's open timestamp built from the open price. Per the docs, instrument market data releases delayed commands against the book state it establishes. **This must be validated in the Phase 0 spike** (§15). If it fails, the fallback is to default to `on_close` with a minimum enforced slippage, and to label it clearly. Tracked as risk R3. |
| Intrabar path | OHLC is converted into four synthetic L1 updates. The order is `Open → High → Low → Close` by default. We enable **`bar_adaptive_high_low_ordering=True`**, which visits the extreme nearest the open first. When both a stop and a target fall inside one bar, the path decides which fills. This is a **heuristic**, flagged on reports by counting "ambiguous bars" (trades where the stop and target were both touched in the same bar). |
| Gaps | A stop that the bar opens beyond fills at the simulated market price (the gap price), not at the stop price. This is engine behavior. |
| Slippage | NautilusTrader models slippage in ticks (`prob_slippage` moves a fill one tick). For bps slippage and spread, we supply a **custom fill model** through the documented extension point `get_orderbook_for_fill_simulation`, which returns a synthetic book offset by `slippage_bps + spread_bps/2` from the reference price. This is about 40 lines of configuration-style code (listed in §5.7), with its own unit tests and a cross-check against vectorbt's `slippage` parameter. |
| Commission | `percent` uses `MakerTakerFeeModel` (taker rate). `fixed` uses `FixedFeeModel`. `per_share` (with min and max) uses a small `FeeModel` subclass (§5.7). |
| Liquidity | By default, unlimited size at the synthetic level. `max_participation` (a percentage of bar volume) is a Phase 3 option via `liquidity_consumption` and the fill model. Reports warn when an order exceeds 1% of the bar's volume. |
| Cash | A `CASH` account rejects orders that exceed available cash, and the rejection is logged as a run warning. A `MARGIN` account is required for shorts. |
| Shorting | Allowed only with `account: margin`. No borrow availability model. Borrow cost is an optional flat annual bps charge (Phase 3, via account adjustments if supported, otherwise a documented post-hoc cost; tracked as risk R8). |
| Dividends | With `total_return` adjustment, dividends are embedded in prices. With `split_only`, dividends are **ignored**: NautilusTrader has no dividend cash event for equities. This is a gap (R6). |
| Determinism | Fixed `random_seed` for the fill model. Data is sorted by `ts_init`. Pinned versions. The run manifest records everything. |
| End of test | Open positions are closed on the last bar if `exit_on_last_bar` (default `true`), so trade statistics are complete. Otherwise they are reported as open. |

### 5.6 Spec-to-engine adapter design

The adapter has two halves. **Our compiler** (vectorized, pure functions) turns spec + params + data into a `SignalPlan`. **The backend** feeds the plan to the engine, which does all simulation.

```mermaid
flowchart LR
    S[Spec + params] --> R[resolve params<br/>+ validate]
    R --> G[Indicator DAG<br/>topological order]
    D[DataBundle<br/>bars per symbol × TF<br/>with available_at] --> I
    G --> I[Compute indicators<br/>per TF, vectorized<br/>TA-Lib / pandas-ta-classic]
    I --> A[Align to base TF<br/>as-of join on available_at]
    A --> C[Evaluate condition trees<br/>→ boolean arrays]
    C --> P[SignalPlan<br/>per symbol × base bar:<br/>long_entry, long_exit,<br/>short_entry, short_exit,<br/>stop/tp/trail distances,<br/>rank score, sizing inputs]
    P --> B[EngineBackend.run]
    B --> N[NautilusBackend:<br/>instruments, venue, fee+fill models,<br/>bars ts_init=close,<br/>SpecStrategy]
    N --> E[EngineResult<br/>fills, positions, orders,<br/>account equity series]
```

#### Interfaces (Python, abridged)

```python
class SignalPlan(BaseModel):
    """Compiled, engine-agnostic decisions per symbol per base bar."""
    base_timeframe: Timeframe
    symbols: list[str]
    index: dict[str, np.ndarray]           # available_at (ns, UTC) per symbol
    signals: dict[str, pl.DataFrame]       # columns: long_entry, long_exit, short_entry, short_exit (bool)
    risk_levels: dict[str, pl.DataFrame]   # stop_dist, tp_dist, trail_dist (price units, NaN = none)
    rank_score: dict[str, np.ndarray] | None
    sizing: SizingSpec
    risk: RiskSpec
    portfolio: PortfolioSpec | None
    warmup_end: dict[str, int]             # first tradable index per symbol
    plan_hash: str

class EngineBackend(Protocol):
    """Swappable simulation backend."""
    name: str
    version: str
    def capabilities(self) -> BackendCapabilities: ...       # e.g. supports_trailing, supports_next_open
    def prepare(self, bundle: DataBundle, run: RunConfig) -> PreparedContext: ...   # load once per worker
    def run(self, ctx: PreparedContext, plan: SignalPlan, run: RunConfig,
            progress: ProgressSink, cancel: CancelToken) -> EngineResult: ...
    def reset(self, ctx: PreparedContext) -> None: ...       # reuse loaded data across trials

class EngineResult(BaseModel):
    """Normalized output shared by all backends."""
    fills: pl.DataFrame          # ts, symbol, side, qty, price, commission, order_id, tag(entry|exit|stop|tp|trail)
    trades: pl.DataFrame         # round trips: entry/exit ts & price, qty, pnl, return, bars_held, exit_reason, mae, mfe
    equity: pl.DataFrame         # ts, equity, cash, gross_exposure, net_exposure (one row per base bar)
    orders: pl.DataFrame         # submitted/rejected/cancelled with reasons
    engine_stats: dict[str, float]  # native library statistics, untouched
    warnings: list[RunWarning]
```

#### `SpecStrategy` (the only class that runs inside the engine)

This is a generic NautilusTrader `Strategy` subclass. Its job is **routing decisions, not simulation**.

```text
on_start:   subscribe to base-TF bars for each instrument; build per-symbol cursor into SignalPlan
on_bar(bar):
    i = cursor[symbol].advance_to(bar.ts_init)      # assert plan.index[symbol][i] == bar.ts_init (hard fail otherwise)
    if i < warmup_end[symbol]: return
    row = plan.signals[symbol][i]
    if position open and (exit signal or max_bars reached): submit market close (tag=exit)
    if portfolio mode and this is a rebalance bar: defer to on_rebalance (all symbols at this ts collected first)
    elif entry signal and flat (or pyramiding allows):
        qty = size(sizing, equity=portfolio.equity(), ref_price=bar.close, stop_dist=row.stop_dist)
        submit bracket via order_factory.bracket(entry=MARKET,
               sl=StopMarket(entry_ref - stop_dist) if stop, tp=Limit(...) if tp)
        if trailing: submit TrailingStopMarket(offset=trail_dist) linked OCO
on_rebalance(ts): rank symbols with entry signal by rank_score[ts], select top N,
                  submit closes for dropped symbols first, then entries with target weights
on_order_rejected / on_order_denied: record RunWarning (e.g. insufficient cash)
```

**Notes:**
- The bar-to-plan **cursor assertion** is a cheap integrity check. If the engine ever delivers a bar whose `ts_init` does not match the plan row, the run fails loudly instead of trading on misaligned signals.
- Sizing uses `bar.close` of the decision bar as the reference price, which is known at decision time. The actual fill price comes from the engine. With `next_open`, the quantity is based on the prior close. This is standard and documented. The cash account rejects orders that exceed cash, and a `sizing.cash_buffer` (default 1%) reduces rejections from gaps.
- The stop distance is computed at signal time (for example `2 × ATR[N]`). Bracket stop prices are set relative to the **actual fill price** inside `on_order_filled` (the bracket is attached post-fill using OTO contingency). This avoids a stop anchored to a stale reference price.
- For `per_symbol` mode, the batch runner runs one engine per symbol, as independent backtests with separate cash. For `portfolio` mode, it runs one engine with all instruments and shared cash.

#### Multi-timeframe alignment (the riskiest glue; heavily tested)

1. Each timeframe's bars are loaded or resampled **independently** from the finest available source. Resampling uses Polars `group_by_dynamic` with `closed="left", label="left"` aligned to exchange sessions (daily and weekly bars are session-based via `exchange_calendars`, not UTC-midnight based).
2. Every bar has `available_at = bar close timestamp`. A partial (still forming) higher-timeframe bar is **never** materialized.
3. Higher-timeframe series are mapped to the base timeframe with `join_asof(left_on=base.available_at, right_on=htf.available_at, strategy="backward")`. At each base bar, you see the most recent HTF bar that **closed at or before** the base bar's close.
4. Base timeframes *larger* than a referenced timeframe (for example, a 1d strategy referencing 1h data) are allowed only with an explicit aggregation function (for example `last(rsi@1h)`), and the same as-of rule applies.

*Gap noted:* NautilusTrader can aggregate higher-timeframe bars internally and deliver them to the strategy, which would make the alignment "engine-native". We still precompute because the indicator catalog (TA-Lib) is vectorized and much broader than Nautilus's built-in indicators, and because vectorized precomputation keeps sweeps fast. Mitigation: the dedicated MTF leakage tests in §12.3, plus an optional "engine-native verification mode" for EMA, SMA, and RSI, where `SpecStrategy` recomputes those indicators with Nautilus's streaming indicators and asserts equality with the precomputed values.

### 5.7 Exact list of custom code in the execution path

Everything not listed here is either outside the execution path (API, GUI, storage) or library code.

| # | Module | What it does | Why it is not "simulation" | Primary tests |
|---|--------|--------------|----------------------------|---------------|
| G1 | `compiler/resolve.py` | Substitutes parameters and validates ranges and constraints | Pure data transformation | Unit, Hypothesis |
| G2 | `compiler/indicators.py` | Topological ordering of the indicator DAG. Calls TA-Lib / pandas-ta-classic. Computes warm-up | Calls library functions only | Catalog causality suite |
| G3 | `compiler/formula.py` | Lark grammar → AST → vectorized NumPy/Polars evaluation of arithmetic, rolling, and logical operators | Thin operators (`shift`, `rolling_max`, comparisons). Each operator has a reference implementation test | Unit, Hypothesis, causality |
| G4 | `compiler/align.py` | Multi-timeframe as-of alignment. Cross-symbol calendar alignment | Data plumbing | Leakage suite (§12.3) |
| G5 | `data/resample.py` | Bar resampling to higher timeframes | Data plumbing | Cross-check vs. provider-native higher-TF bars |
| G6 | `data/adjust.py` | Applies split and dividend adjustment factors | Data plumbing | Golden tests vs. provider adjusted series |
| G7 | `engine/nautilus/strategy.py` (`SpecStrategy`) | Reads the plan and submits native orders. Computes sizing quantity. Ranks for rebalance | Decides *what to order*. The engine decides *what happens* | Cross-validation vs. vectorbt and bt |
| G8 | `engine/nautilus/fill_model.py` | bps slippage and spread via a synthetic book (documented extension point) | Configures the engine's own fill model | Unit vs. hand-computed fills, cross-check |
| G9 | `engine/nautilus/fees.py` | Per-share commission with min and max | Fee formula only | Unit |
| G10 | `engine/nautilus/data.py` | DataFrame → Nautilus `Bar` objects with `ts_init = close`, instrument definitions, and open-price quote ticks for `next_open` | Data plumbing | Timestamp tests, fill-timing tests |
| G11 | `engine/nautilus/results.py` | Normalizes Nautilus reports into `EngineResult` (fills → round-trip trades, equity series) | Reformatting. Totals are reconciled against the engine's account balance | Reconciliation test: Σ trade PnL − fees = Δ equity |
| G12 | `metrics/custom.py` | Metrics with no library implementation (§11) | Post-run analytics, isolated | Cross-check vs. quantstats where possible |

### 5.8 Known pitfalls and how the design prevents them

| # | Leakage / error source | Prevention in the design | Test that catches it |
|---|------------------------|--------------------------|----------------------|
| P1 | **Indicator warm-up.** Using indicator values before enough history exists, or computing from a window that starts at the backtest start (which differs from live) | Data loads `start − warmup_bars × safety(1.5)` bars before `start`. Trading is disabled until `warmup_end`. NaN compares as false. | Shift `start` by ±k bars → signals after `max(start)+warmup` must be identical. |
| P2 | **Look-ahead in formulas** (negative shift, centered windows, `bfill`) | The grammar forbids negative shifts. Rolling operators are trailing-only. The compiler never uses `bfill`, `interpolate`, or centered windows (enforced by a grep/AST lint in CI). | **Truncation invariance**: for random cut points t, `signals(data[:t]) == signals(data)[:t]` for every preset and for random specs generated by Hypothesis. |
| P3 | **Multi-timeframe leakage.** Seeing the current day's daily close at 10:00 | `available_at` = bar close. Backward as-of join. No partial HTF bars. | Construct data where the daily close is a "poison" value (1e9) that only exists at session end. Assert no hourly signal before the close ever references it. Plus truncation invariance on base bars. |
| P4 | **Bar timestamp convention.** Open-labeled bars fed as close-labeled bars let the engine see a bar before it formed | G10 sets `ts_init` = close explicitly, from the provider's label convention, which is recorded in provider metadata. Daily bars use the session close from `exchange_calendars`. | Unit test per provider. Fill-timing test: a strategy that buys on bar N must never have a fill timestamp earlier than close(N). |
| P5 | **Adjusted prices.** Back-adjusted series change history when new dividends arrive, and adjusted prices distort per-share commissions and price thresholds (e.g. "close > $5") | Snapshot-based storage (§7.5): every run pins a snapshot. Adjustment mode is explicit in the spec. Reports state the mode. Docs warn about price-level thresholds with `total_return`. | A re-run on the same snapshot gives identical results. A golden test for split handling (AAPL 2020 4:1 split, no fake −75% return). |
| P6 | **Cross-symbol joins** (portfolio mode). Forward-filling a halted or late-listed symbol, or aligning on a union index where one symbol's bar is from the future | Calendar alignment per exchange. A symbol is tradable at bar t only if it has a real bar at t. Forward-fill is allowed only for *valuation* (inside the engine, last price), never for signals. Ranking includes only symbols with a real bar. | Inject a missing bar or a late IPO → assert no signal and no trade for that symbol at that timestamp, and no rank leakage. |
| P7 | **Optimization on evaluation data** (selection bias) | Walk-forward and holdout are first-class (§6.4). The final report separates in-sample and out-of-sample metrics. The deflated Sharpe ratio accounts for the number of trials. | A test optimizes on pure random-walk data → the OOS Sharpe distribution centers on ~0, and the overfit warning fires. |
| P8 | **Survivorship bias** | Universe runs show a warning badge when the provider lacks delisted symbols. The schema stores `delisted_at` (§7.6). | N/A (data limitation). Documented. |
| P9 | **Timezone / DST errors** in intraday data | Everything is stored as UTC ns timestamps plus the exchange tz. Sessions come from `exchange_calendars`. | DST-boundary fixture tests (March/November). |
| P10 | **Metric errors** (annualization, risk-free rate, sample vs. population stdev) | Library functions only. The annualization factor is derived from the base timeframe and documented. | Cross-check empyrical-reloaded vs. quantstats vs. Nautilus on the golden suite. |
| P11 | **Same-bar stop and target ambiguity** | Engine heuristic (adaptive ordering). Ambiguous bars are counted and reported. | Fixture with a wide bar containing both levels → assert the documented outcome and the warning. |
| P12 | **Data snooping through the GUI** (the user peeks at the OOS window repeatedly) | Optional "locked holdout": a date range hidden from all runs until explicitly unlocked, with the unlock logged. | UI test. |

### 5.9 Performance approach

- **Vectorize everything before the engine.** Indicators come from TA-Lib (C). Formulas use NumPy and Polars. Resampling and joins use Polars. Parquet is read with column projection and row-group filtering on time.
- **Per-worker data reuse.** The worker initializer loads the `DataBundle` and calls `backend.prepare()` once per optimization. Trials call `reset()` and `run()`. For each trial, only the `SignalPlan` changes.
- **Indicator memoization within a sweep.** An LRU cache keyed by `(symbol, tf, fn, params)`. A trial varying only `slow` reuses `sma_fast`.
- **Multiprocessing** with `ProcessPoolExecutor` (spawn context on macOS). No threads for CPU work.
- **Do not optimize further** until profiling shows a need. If sweeps become the bottleneck, a documented future option is a **two-stage search**: screen candidates with the vectorbt backend *locally for personal use*, then confirm the top K with Nautilus. This is only possible if licensing allows it, which it does not for a sold product, so it stays an option, not the plan.

### 5.10 How correctness is verified (summary; details in §12)

1. **Causality suite.** Truncation invariance and poison-pill tests for every catalog indicator, operator, and preset.
2. **Cross-engine validation.** Every golden preset is run through NautilusBackend and VectorbtBackend (and BtBackend for rebalancing presets), and trades, equity, and metrics are compared within tolerances.
3. **Accounting reconciliation.** `initial_capital + Σ realized PnL − Σ fees + unrealized = final equity`, to the cent, on every run (a runtime assertion, not just a test).
4. **Golden regression results** per preset, pinned to a frozen data fixture.
5. **Hand-computed micro-scenarios.** Ten-bar synthetic series where the expected trades are computed by hand (stop gap-through, trailing ratchet, commission minimum, rejected order due to cash).

### 5.11 Findings from the first working version (2026-11-01)

The first working version (branch `first-working-version`) runs on NautilusTrader 1.231.0. Building it surfaced these engine facts, which change parts of this design:

**1. NautilusTrader 1.231's return statistics are wrong for cash accounts, so we compute them ourselves.** The engine's trade statistics (win rate, expectancy, average and largest winner and loser) come from each position's realized PnL and are correct; we use them. Its time-series statistics (Sharpe, Sortino, volatility, and a returns-based "profit factor") are built from a daily series that 1.231 derives **from the account balance** (`PortfolioAnalyzer._calculate_portfolio_returns`, documented as "derived from account balances"). In a cash account the balance is cash only, so the series is −95% on buy days, 0 while holding, and up to +3,000% on sell days. For SMA Crossover on SPY it reported Sharpe 0.53, Sortino 13.1 and volatility 1,316%, against Sharpe 0.69 and volatility 12.1% on the true equity curve. Setting `PortfolioConfig.snapshot_interval_ms` does not change this in 1.231. **Current approach:** return metrics come from empyrical-reloaded on a mark-to-market equity curve (cash + position × close), rebuilt from the engine's fills and asserted against the engine's final balance on every run.

**2. NautilusTrader 2.0 fixes it, with one setting to watch.** A spike on 2.0.0rc8 (SMA Crossover without a stop, SPY 2005–2026) gave:

| | 2.0, `equity_curve=False` | 2.0, `equity_curve=True` | Ours (empyrical, trading days) |
|---|---|---|---|
| Sharpe | 15.84 (falls back to per-trade returns) | 0.561 (252) / **0.6755** (365) | **0.6764** |
| Volatility | 340% | 10.6% (252) / **12.78%** (365) | **12.79%** |
| Max drawdown | −8.0% | **−32.32%** | **−32.32%** |
| Total growth | 6.01× | **5.5098×** | **5.5098×** |

With `PortfolioConfig(equity_curve=True)`, 2.0 records a mark-to-market snapshot at each UTC midnight. Its curve matched ours exactly (maximum daily difference 0.0). That series has one entry per *calendar* day, so its default 252-day annualization understates Sharpe and volatility by about 17%. Constructing the statistics with `period=365` (e.g. `SharpeRatio(365)`, `ReturnsVolatility(365)`, `SortinoRatio(365)`) brings them within 0.001 of ours. The returns-based "Profit Factor" in that group stays a ratio of daily returns, not of trades, so we keep the trade-based profit factor (§11.3).

**3. The 2.0 migration is a real port, not a version bump.** 2.0 needs Python 3.13+. Its Python API wraps the Rust core: `StrategyConfig` cannot be subclassed with extra fields; fee rates move from the instrument to `MakerTakerFeeModel(maker_rate, taker_rate)`; `Portfolio.analyzer` is replaced by `BacktestEngine.get_result()` (`stats_pnls`, `stats_returns`, `returns_series`); and many imports change (`nautilus_trader.backtest`, `nautilus_trader.model`, `nautilus_trader.execution`). All NautilusTrader imports already live in `engine/nautilus_backend.py`, so the port is contained there (the import-linter contract in §14.1 will enforce this once added).

**4. Other engine behaviours confirmed:**
- An order submitted in `on_bar` fills at that bar's close, which matches the `on_close` fill timing (§5.5). `next_open` is still to be built.
- A close order does not fill synchronously inside `on_bar`, so a same-bar reversal is queued and submitted from `on_position_closed`.
- With pandas 3 copy-on-write, `BarDataWrangler` receives read-only buffers and fails, so bars are built directly (`Bar(...)` with `ts_event = ts_init = bar close`).

**Migration plan (when 2.0 is released):** port `engine/nautilus_backend.py` to the 2.0 API and move to Python 3.13. Set `equity_curve=True` and register 365-day Sharpe, Sortino and volatility. Add a test asserting that the engine's statistics match empyrical on our equity curve (Sharpe and volatility within 0.005, max drawdown and total return within 1e-6). Then switch the report to the engine's statistics, keeping empyrical as the cross-check (§12.6).

---

## 6. Optimization design

### 6.1 Principles

- **One execution path.** Each trial is a normal backtest: `compile(spec, params) → SignalPlan → NautilusBackend.run`. The optimizer is pure orchestration.
- **The search space comes from the spec.** Parameters with `optimize: true` define the space. The user can narrow ranges per optimization run without changing the strategy.
- **Validation is part of the optimization definition.** Every optimization declares how it is validated. "None (in-sample only)" is allowed but shows a red overfit badge.

### 6.2 Search methods (all via Optuna)

| Method | Optuna component | When to use | Notes |
|--------|------------------|-------------|-------|
| Grid | `GridSampler` | ≤ 3 params and ≤ ~2,000 combinations. Best for heatmaps. | The UI shows the combination count and estimated time before starting. Hard cap is configurable (default 20,000). |
| Random | `RandomSampler(seed)` | Baseline. High-dimensional spaces. Robustness sampling. | |
| **Bayesian (default)** | `TPESampler(seed, multivariate=True, group=True, constant_liar=True)` | General use. 4–10 params, 100–1,000 trials. | `constant_liar` keeps parallel workers from proposing the same points. TPE handles int, float, and categorical parameters and conditional spaces natively. |
| Multi-objective | `NSGAIISampler` | e.g. maximize Sharpe *and* minimize max drawdown. The result is a Pareto front. | Phase 3. |
| CMA-ES | `CmaEsSampler` | Continuous-only spaces with many trials. | Optional, Phase 3. |

**Recommendation and rationale.** TPE is the default because it is sample-efficient for the mixed int, float, and categorical spaces our spec produces, works well with parallel workers, and needs no tuning. Optuna has an MIT license, is actively maintained (v5.0 released 2026-09-07), supports pruning and constraints, and has a resumable `JournalStorage`. *Rejected:* scikit-optimize (stale since 2024), Nevergrad (less maintained, weaker storage and resume support), and Hyperopt (less active, no built-in constraint handling).

### 6.3 Objectives and constraints

**Objectives** (pick one, or two for multi-objective). The names map to metric keys in §11:
`sharpe`, `sortino`, `calmar`, `cagr`, `total_return`, `profit_factor`, `expectancy`, `sqn`, `omega`, `ulcer_performance_index`, `deflated_sharpe` (only meaningful across trials), and **composite**:

```jsonc
"objective": {
  "type": "composite",
  "formula": "sharpe * min(1, trades / 50) - 2 * max(0, max_drawdown - 0.25)",
  "direction": "maximize"
}
```

Composite formulas use the same safe Lark grammar with metric names as variables. There is no `eval`.

**Constraints** are hard filters, evaluated after each trial:

```jsonc
"constraints": [
  { "metric": "max_drawdown", "op": "<=", "value": 0.25 },
  { "metric": "trades",       "op": ">=", "value": 30 },
  { "metric": "exposure",     "op": ">=", "value": 0.2 }
]
```

A trial that violates a constraint is stored with `feasible=false`. It gets its objective value for display, but is excluded from ranking and promotion. Optuna's `constraints_func` is used so TPE learns to avoid infeasible regions.

### 6.4 Overfitting safeguards (first-class)

| Safeguard | Design | Default |
|-----------|--------|---------|
| **Holdout (train/test split)** | Optimize on `[start, split)`. The top-K configurations are evaluated once on `[split, end]`. | 70/30 by time. On by default. |
| **Walk-forward optimization (WFO)** | N folds, anchored (expanding) or rolling. In each fold, optimize on the in-sample window and evaluate the best parameters on the next out-of-sample window. OOS segments are stitched into one equity curve. The output is **walk-forward efficiency** (OOS annualized return ÷ IS annualized return) and the parameter drift across folds. | 5 anchored folds, OOS = 20% of each fold window. |
| **Locked final holdout** | Optional date range excluded from all optimization and visible only after an explicit "unlock", which is logged in the run manifest. | Off by default. Recommended in the UI for serious use. |
| **Parameter stability / sensitivity** | For each top-K configuration, evaluate its **neighborhood** (±1 step per parameter, or a sample of the ±10% box for continuous parameters). Report the neighborhood median and its ratio to the peak, and rank by a *robust score* = `0.5 × peak + 0.5 × neighborhood median`. | On. Top-10, budget ≤ 20% extra trials. |
| **Deflated Sharpe Ratio (DSR)** | Bailey & López de Prado (2014). Probability that the best Sharpe is > 0 after accounting for the number of trials, return skew, and kurtosis. **Custom metric** (no maintained library implements it), isolated in `metrics/custom.py`, with a test against the paper's worked example. | Shown for every optimization. |
| **Probability of Backtest Overfitting (PBO)** | Combinatorially symmetric cross-validation (CSCV, Bailey et al. 2015) over the trial × time-block return matrix. Custom, isolated, tested against the paper's toy examples. | Phase 3. |
| **Minimum evidence** | Warn if the OOS window has < 30 trades, or < 2 years for daily bars. | On. |
| **Monte Carlo of trades** | Resample the trade order (bootstrap) to get a drawdown and return distribution (§11.4). | Phase 3. |

**Overfit badge logic** (shown in the GUI and returned in API results under `overfit_assessment`):

| Level | Rule (any rule triggers) |
|-------|--------------------------|
| 🔴 **Likely overfit** | OOS Sharpe < 0.5 × IS Sharpe; DSR < 0.5; or robust score < 0.6 × peak |
| 🟠 **Caution** | OOS Sharpe 0.5–0.75 × IS; DSR 0.5–0.9; or < 30 OOS trades; or no validation configured |
| 🟢 **Looks robust** | None of the above, and WFO efficiency ≥ 0.6 |

Each badge links to an explanation listing exactly which rules fired, with numbers. The thresholds live in configuration and are documented as heuristics, not guarantees.

### 6.5 Parallelism

```mermaid
flowchart LR
    O[Optimization job] --> ST[(Optuna RDBStorage<br/>Postgres schema optuna)]
    O --> P1[Worker 1: load bundle once,<br/>loop: study.ask → compile →<br/>backend.reset+run → study.tell]
    O --> P2[Worker 2 ...]
    O --> PN[Worker N]
    P1 --> ST
    P2 --> ST
    PN --> ST
    P1 --> DB[(Postgres trials summary<br/>batched writes)]
```

- Each worker process opens the same Optuna study backed by `RDBStorage` on Postgres (a separate `optuna` schema), which is safe for many processes and many worker containers. Workers use the ask/tell interface. An optimization job can therefore fan out across several worker containers later, without any change.
- Seeds: the sampler seed is `hash(opt_seed, worker_id)`, and trials store their own fill-model seed. **A trial is reproducible on its own**, though the full parallel study order is not. This is a documented limitation. Set `workers=1` for a bit-exact study replay.
- Walk-forward folds run **sequentially per fold**, with trials parallel inside each fold. That keeps the progress display meaningful and the memory use bounded.
- Memory guard: worker count is clamped so `workers × bundle_size < 50%` of available RAM.

### 6.6 Storage, progress, cancellation, resume

- `optimizations` row: definition, status, progress, and best-so-far (§8).
- `optimization_trials` rows: params JSON, metrics JSON (a compact set of about 25 keys), feasibility, fold, and duration. Trial equity curves are **not** stored by default (to save space). They are stored only for the top-K and for promoted trials, which are re-run as full backtests with full artifacts.
- Progress: `completed/total` trials, ETA from the moving average of trial durations, best value, and a live convergence plot streamed over SSE.
- **Cancel:** sets the flag. Workers finish the current trial and stop. The study stays resumable.
- **Resume:** `POST /v1/optimizations/{id}:resume` reopens the study in Postgres, counts completed trials, and continues to the budget. Grid resumes skip completed grid points (`GridSampler` tracks them in study storage).

### 6.7 Presentation

- **Ranked table:** sortable by objective, robust score, OOS metric, trades, or max DD. Infeasible trials are greyed out. Columns are configurable.
- **Heatmaps:** a 2-parameter heatmap of the objective (other parameters fixed at the best values, or marginalized by median, toggleable). For 3 or more parameters, a pair selector. Plotly.
- **Parallel coordinates plot** of all trials, colored by objective (Plotly `parcoords`). Brushing filters the table.
- **Parameter importance** (Optuna `get_param_importances`, fANOVA-based) and a **slice plot** per parameter.
- **Convergence plot** (best value vs. trial).
- **Walk-forward view:** fold timeline, IS vs. OOS metrics per fold, stitched OOS equity curve, and the parameter drift chart.
- **Stability panel:** neighborhood distribution for the selected configuration.
- **Promote:** select a trial, then "Save as new version". This creates `strategy_versions(n+1)` with the parameter defaults set to the trial's values. Its lineage links to the optimization and trial, and a full backtest runs automatically.

---

## 7. Data layer

### 7.1 Provider abstraction

```python
class DataProvider(Protocol):
    """A market-data source; implementations live in stratify.data.providers."""
    id: str                                    # "yfinance", "tiingo", "alpaca", "massive", "csv"
    license: ProviderLicense                   # personal_only | commercial_byok | redistributable; terms_url
    capabilities: ProviderCaps                 # asset classes, timeframes, max history per TF, adjusted?, actions?, delisted?
    bar_label: Literal["open", "close"]        # timestamp convention (pitfall P4)
    def search_symbols(self, query: str) -> list[SymbolInfo]: ...
    def fetch_bars(self, symbol: str, tf: Timeframe, start: date, end: date) -> pl.DataFrame: ...   # raw, unadjusted if possible
    def fetch_actions(self, symbol: str) -> pl.DataFrame: ...   # splits, dividends (ex-date, ratio/amount)
```

| Provider | Phase | License posture | Notes |
|----------|-------|-----------------|-------|
| **yfinance** (Apache-2.0 library) | MVP default | ⚠️ **Yahoo data is for personal use only.** The yfinance README states this. The library license does not grant data rights. | Daily history is broad. Intraday history is shallow: about 730 days for 1h, and 7–30 days for 1m. Unofficial API, so breakage risk. Gives raw OHLC plus split and dividend actions. |
| **CSV / Parquet import** | MVP | The user's own data | Column mapping wizard. The user declares the timestamp convention. |
| **Tiingo** | Phase 2 (BYOK) | Paid plans include commercial tiers. The user supplies a key. | Clean adjusted EOD data. Intraday via IEX. |
| **Alpaca Market Data** (`alpaca-py`, Apache-2.0) | Phase 2 (BYOK) | Free tier with an account. Terms restrict redistribution. | Equities and crypto, minute bars, deep history. |
| **Massive** (formerly Polygon.io, rebranded 2025-10-30) | Phase 3 (BYOK) | Commercial plans available | Equities, options, indices, FX, crypto. Has delisted tickers, which addresses survivorship bias. |
| **Crypto exchanges via CCXT** (MIT) | Phase 3 | Exchange terms vary | 24/7 calendar. |

### 7.2 Ingestion flow

1. Run validation determines the required `(symbol, timeframe, range incl. warmup)` set.
2. The cache manifest is checked. Missing ranges are queued as **data jobs**, which show progress in the UI. If the provider is unreachable, the run fails fast with `data_unavailable`, listing exactly which ranges are missing. A nightly scheduled job (a Procrastinate periodic task) refreshes all cached symbols.
3. The fetcher retrieves **raw (unadjusted) OHLCV plus corporate actions** when the provider offers them. Otherwise it stores the provider's adjusted series and marks `adjustment_source=provider`.
4. Normalization: UTC ns timestamps, `available_at` = bar close (per the provider's label convention and the exchange calendar), dedupe, sorted, schema-checked (Pandera-style checks: `high ≥ max(open, close)`, `low ≤ min(open, close)`, `volume ≥ 0`, no duplicate timestamps, monotonic). Bad rows are quarantined, and a data-quality report is stored.
5. Write to the Parquet bar cache (§7.5) and update `data_coverage` in Postgres.
6. **Incremental refresh** appends new bars. If newly fetched actions change the adjustment factors, a **new snapshot** is created. Old snapshots remain for reproducibility.

### 7.3 Symbols

- Canonical ID: `<EXCHANGE_MIC>:<TICKER>`, e.g. `XNAS:AAPL`. Users and the API may pass a plain `AAPL`, which resolves through `symbol_aliases` with a disambiguation error if needed.
- `symbols` table: asset class (`equity`, `etf`, `index`, `crypto`, `fx`), currency, exchange, calendar code, tick size, lot size, listing and delisting dates, and the provider symbol map.
- Indices (e.g. `^GSPC`) are flagged **non-tradable**. They can be used as benchmarks and signal sources, and the validator suggests a tracking ETF for trading.
- Named universes (`sp500_current`, `nasdaq100_current`, `sector_etfs`) are shipped as static lists. They are labeled *current constituents* (survivorship warning).

### 7.4 Corporate actions and adjustment modes

| Mode | Signal prices | Execution prices | Dividends | Use when |
|------|---------------|------------------|-----------|----------|
| `total_return` (default) | Split and dividend back-adjusted | Same adjusted series | Embedded in price | Most strategy research. Matches "adjusted close" conventions. |
| `split_only` | Split-adjusted | Same | **Ignored** (gap R6). The report shows the dividend yield that was not captured. | Price-level rules (e.g. "close > $5"), intraday |
| `raw` | Unadjusted | Unadjusted | Ignored | Debugging only. A warning appears if a split occurs in range. |

Adjustment factors are computed by Stratify (G6) from stored actions using the standard multiplicative back-adjustment, and **cross-checked against the provider's own adjusted close** (tolerance 1e-6 relative) when available. Adjustment is applied **to the snapshot as of its creation date**, so adding a later dividend never changes an existing snapshot.

### 7.5 Storage layout (results as CSV)

**Amendment v1.1: backtest results are stored as CSV**, because CSV is familiar and every result file can be downloaded and opened directly in Excel, Google Sheets, or pandas. The **market data cache stays in Parquet**. Users never see it directly; it is large (multi-year intraday bars), typed, and read with column and time-range filtering on every run. CSV would make that cache several times larger and slower, and gives no user benefit, since users get bar exports as CSV on request (`GET /v1/data/bars?format=csv`).

Object store layout (a volume in the beta, an S3 bucket later; keys are identical):

```
artifacts/
├── results/<owner_id>/<run_id>/
│   ├── manifest.json          # spec_hash, params, run_config, snapshot ids+hashes, lib versions, seeds, file schemas
│   ├── metrics.csv            # key,value,unit,group,source
│   ├── trades.csv             # one row per round trip (columns below)
│   ├── equity.csv             # one row per base bar
│   ├── fills.csv
│   ├── orders.csv             # incl. rejected/cancelled with reason
│   ├── monthly_returns.csv    # year,jan..dec,year_total (strategy) + benchmark rows
│   └── drawdowns.csv          # top-10 drawdowns
├── exports/<owner_id>/<run_id>/<template_version>/report.{xlsx,pdf,html}, results.zip   # generated on request, cached
├── optimizations/<owner_id>/<opt_id>/trials.csv, folds.csv                                 # exported snapshots
└── bars/provider=yfinance/tf=1d/symbol=XNAS_AAPL/raw.parquet, actions.parquet, snapshots/<snap_id>.factors.parquet
```

**CSV format contract** (every results file follows it):

| Rule | Value |
|------|-------|
| Dialect | RFC 4180, UTF-8 without BOM, comma separator, `\n` line endings, header row, fields quoted only when needed |
| Numbers | `.` as the decimal separator, no thousands separators. Floats are written with **shortest round-trip precision** (Polars default; never rounded), so reading them back gives the identical float. |
| Timestamps | ISO-8601 in UTC with `Z` (`2026-10-30T20:00:00Z`). Daily bars use the session close time. Excel exports convert to exchange-local time (§11.5). |
| Nulls | An empty field. NaN is never written. |
| Booleans | `true` / `false` |
| Schema | Each file's column names, types, units, and descriptions are declared in `manifest.json` → `files.<name>.schema`. Readers use this declared schema (`pl.read_csv(schema=...)`) and **never infer types**. |
| Size | Plain `.csv` up to 50 MB. Larger files (for example, 1-minute equity over many years) are stored as `.csv.gz`, and the download endpoint decompresses on the fly. |
| Immutability | Files are written once to a temporary key, then renamed into place. A run is `succeeded` only after all files and their SHA-256 hashes are recorded in `run_results.artifacts`. |

`trades.csv` columns: `trade_id, symbol, direction, entry_time, entry_price, exit_time, exit_price, quantity, gross_pnl, commission, slippage_cost, net_pnl, return_pct, bars_held, holding_days, exit_reason (signal|stop_loss|take_profit|trailing_stop|max_bars|end_of_test), mae_pct, mfe_pct, ambiguous_bar, entry_order_id, exit_order_id`.

`equity.csv` columns: `timestamp, equity, cash, gross_exposure, net_exposure, drawdown_pct, benchmark_equity, open_positions`.

Bar snapshots are stored as **raw bars plus an adjustment factor table**, and the adjusted series is derived deterministically at load time. `snapshot_hash = sha256(raw_rows_hash || factors_hash)`, and every run pins its `snapshot_id` and hash.

The **market data cache is shared across users** (one copy per symbol, provider, and timeframe), because bars are not user-specific. This is fine for licensing only while the provider's terms allow it (§7.7).

### 7.6 Survivorship and coverage metadata

`symbols.delisted_at` and `provider_caps.has_delisted` are modeled from day one. Universe runs check `has_delisted`, and when it is false they attach warning `W_SURVIVORSHIP` to the run and the report.

### 7.7 Data licensing path (hosted-first)

Hosting moves this issue from "before monetization" to "before the first external user". When Stratify is hosted, **we** fetch the data and **display it to other people**, which is redistribution.

| Stage | Data posture |
|-------|--------------|
| **Closed beta: internal team** | yfinance, labeled in the UI as "Yahoo Finance data for internal evaluation only". Restricted to invited team members. Accepted as a **known, temporary risk** (R4). Users can also upload their own CSV data, which is stored per user and never shared. |
| **Before any external tester signs in** (hard gate) | Switch the default provider to a **licensed vendor on a plan that permits display to end users of our application** (candidates: Tiingo, Massive (formerly Polygon.io), Alpaca; compare price and terms in a Phase 1 task). Disable yfinance for non-team accounts with a `ProviderLicense` policy (`internal_only`). Block raw bar exports where the vendor's terms forbid them. |
| **Public SaaS** | A redistribution or display license sized to the user count, or bring-your-own-key, where each user supplies their own vendor key and their fetched data is cached **per user** (the cache is partitioned by `owner_id` for BYOK providers). Get legal review of vendor terms before launch. |
| **Desktop app (later)** | Bring-your-own-key providers plus an optional yfinance community plugin that the user installs, with Yahoo's terms shown. Each user's machine fetches its own data. |

---

## 8. Database schema

Postgres 17, managed through SQLAlchemy 2 models and Alembic migrations. Results files (CSV) live in the object store, and the database records their keys and hashes. JSON payloads are validated by Pydantic and stored as `jsonb`. Every user-owned table has `owner_id`, and the repository layer always filters by it (§13). For the later desktop app, models use SQLAlchemy's generic `JSON` type with a `JSONB` variant on Postgres. Postgres-only features (full-text search, `LISTEN/NOTIFY`) are confined to the `SearchBackend` and `JobQueue` implementations.

```mermaid
erDiagram
    users ||--o{ api_keys : has
    users ||--o{ strategies : owns
    strategies ||--o{ strategy_versions : versions
    strategy_versions ||--o{ runs : "executed as"
    optimizations ||--o{ optimization_trials : contains
    strategy_versions ||--o{ optimizations : "optimized in"
    optimization_trials |o--o| runs : "promoted/full run"
    optimizations ||--o{ wf_folds : has
    runs ||--|| run_results : produces
    runs ||--o{ exports : "exported as"
    jobs ||--o| runs : executes
    jobs ||--o| optimizations : executes
    comparisons }o--o{ runs : includes
    data_snapshots ||--o{ runs : "pinned by"
    symbols ||--o{ data_snapshots : has
```

```sql
-- Identity & access ---------------------------------------------------------
CREATE TABLE users (
  id            BIGSERIAL PRIMARY KEY,
  email         CITEXT UNIQUE NOT NULL,
  display_name  TEXT,
  oidc_issuer   TEXT NOT NULL, oidc_subject TEXT NOT NULL,
  role          TEXT NOT NULL DEFAULT 'user',      -- user | admin
  plan          TEXT NOT NULL DEFAULT 'beta',      -- read by Entitlements
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now(), last_login_at TIMESTAMPTZ, disabled_at TIMESTAMPTZ,
  UNIQUE (oidc_issuer, oidc_subject)
);
CREATE TABLE invites (
  email CITEXT PRIMARY KEY, invited_by BIGINT REFERENCES users(id),
  cohort TEXT NOT NULL DEFAULT 'internal',         -- internal | external (gates data providers, §7.7)
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(), accepted_at TIMESTAMPTZ
);
CREATE TABLE sessions (
  id TEXT PRIMARY KEY,                             -- sha256 of the session token
  user_id BIGINT NOT NULL REFERENCES users(id),
  csrf_token TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL, expires_at TIMESTAMPTZ NOT NULL,
  ip INET, user_agent TEXT
);
CREATE TABLE api_keys (
  id            TEXT PRIMARY KEY,                  -- 'key_' + ulid
  owner_id      BIGINT NOT NULL REFERENCES users(id),
  name          TEXT NOT NULL,
  prefix        TEXT NOT NULL,                     -- shown in UI, e.g. 'sk_live_Ab3d'
  key_hash      TEXT NOT NULL UNIQUE,              -- sha256(secret); secret = 32 random bytes, never stored
  scopes        JSONB NOT NULL DEFAULT '["read","write","run"]',
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now(), last_used_at TIMESTAMPTZ, expires_at TIMESTAMPTZ, revoked_at TIMESTAMPTZ
);

-- Strategies ----------------------------------------------------------------
CREATE TABLE strategies (
  id            TEXT PRIMARY KEY,                  -- 'stg_' + ulid
  owner_id      BIGINT NOT NULL REFERENCES users(id),
  name          TEXT NOT NULL,
  description   TEXT,
  tags          TEXT[] NOT NULL DEFAULT '{}',
  preset_id     TEXT,
  latest_version INTEGER NOT NULL DEFAULT 1,
  archived_at   TIMESTAMPTZ,
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now(), updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ix_strategies_owner ON strategies(owner_id, updated_at DESC);

CREATE TABLE strategy_versions (                   -- immutable rows
  id            TEXT PRIMARY KEY,                  -- 'stv_' + ulid
  strategy_id   TEXT NOT NULL REFERENCES strategies(id),
  owner_id      BIGINT NOT NULL REFERENCES users(id),
  version       INTEGER NOT NULL,
  spec_version  TEXT NOT NULL,                     -- '1.0'
  spec          JSONB NOT NULL,                    -- canonical form
  spec_hash     TEXT NOT NULL,
  parent_version_id TEXT REFERENCES strategy_versions(id),
  source        TEXT NOT NULL,                     -- gui | api | preset | promotion | migration
  source_ref    TEXT,
  change_note   TEXT,
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (strategy_id, version)
);
CREATE INDEX ix_stv_hash ON strategy_versions(owner_id, spec_hash);

-- Market data (shared, not owner-scoped, except user CSV uploads) -------------
CREATE TABLE symbols (
  id TEXT PRIMARY KEY,                             -- 'XNAS:AAPL'
  ticker TEXT NOT NULL, exchange_mic TEXT, asset_class TEXT NOT NULL, currency TEXT NOT NULL,
  calendar TEXT, tick_size NUMERIC, lot_size NUMERIC, tradable BOOLEAN NOT NULL DEFAULT true,
  name TEXT, listed_at DATE, delisted_at DATE, provider_map JSONB NOT NULL DEFAULT '{}',
  owner_id BIGINT REFERENCES users(id)             -- non-null only for user-uploaded CSV symbols
);
CREATE TABLE data_coverage (
  provider TEXT, symbol_id TEXT REFERENCES symbols(id), timeframe TEXT,
  first_ts TIMESTAMPTZ, last_ts TIMESTAMPTZ, row_count BIGINT, raw_key TEXT, raw_hash TEXT, fetched_at TIMESTAMPTZ,
  PRIMARY KEY (provider, symbol_id, timeframe)
);
CREATE TABLE data_snapshots (
  id TEXT PRIMARY KEY,                             -- 'snap_' + ulid
  provider TEXT NOT NULL, symbol_id TEXT NOT NULL, timeframe TEXT NOT NULL, adjustment TEXT NOT NULL,
  as_of TIMESTAMPTZ NOT NULL, raw_hash TEXT NOT NULL, factors_key TEXT, snapshot_hash TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Jobs (our view; Procrastinate keeps its own tables in schema 'procrastinate') ----
CREATE TABLE jobs (
  id TEXT PRIMARY KEY,                             -- 'job_' + ulid
  owner_id BIGINT NOT NULL REFERENCES users(id),
  kind TEXT NOT NULL,                              -- backtest | batch | optimization | data_sync | export
  queue TEXT NOT NULL,
  procrastinate_job_id BIGINT,
  status TEXT NOT NULL,                            -- queued | running | succeeded | failed | cancelled | interrupted
  progress REAL NOT NULL DEFAULT 0, progress_msg TEXT,
  error JSONB,                                     -- problem+json on failure
  cpu_seconds REAL,                                -- for quotas
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(), started_at TIMESTAMPTZ, finished_at TIMESTAMPTZ, heartbeat_at TIMESTAMPTZ
);
CREATE INDEX ix_jobs_owner_status ON jobs(owner_id, status, created_at DESC);

-- Runs (backtests) ----------------------------------------------------------
CREATE TABLE runs (
  id TEXT PRIMARY KEY,                             -- 'run_' + ulid
  owner_id BIGINT NOT NULL REFERENCES users(id),
  job_id TEXT REFERENCES jobs(id),
  batch_id TEXT,
  strategy_version_id TEXT REFERENCES strategy_versions(id),   -- null if inline spec (stored in manifest)
  params JSONB NOT NULL, run_config JSONB NOT NULL, manifest JSONB NOT NULL,
  symbols TEXT[] NOT NULL, timeframe TEXT NOT NULL, start_date DATE NOT NULL, end_date DATE NOT NULL,
  status TEXT NOT NULL,
  rerun_of TEXT REFERENCES runs(id),
  label TEXT, notes TEXT, tags TEXT[] NOT NULL DEFAULT '{}', starred BOOLEAN NOT NULL DEFAULT false,
  search TSVECTOR,                                 -- strategy name, label, notes, tags, symbols (trigger-maintained)
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(), finished_at TIMESTAMPTZ
);
CREATE INDEX ix_runs_owner ON runs(owner_id, created_at DESC);
CREATE INDEX ix_runs_strategy ON runs(strategy_version_id, created_at DESC);
CREATE INDEX ix_runs_search ON runs USING GIN(search);

CREATE TABLE run_results (
  run_id TEXT PRIMARY KEY REFERENCES runs(id),
  owner_id BIGINT NOT NULL,
  metrics JSONB NOT NULL,                          -- full metric set (§11), incl. per-symbol for batches
  total_return DOUBLE PRECISION, cagr DOUBLE PRECISION, sharpe DOUBLE PRECISION, sortino DOUBLE PRECISION,
  max_drawdown DOUBLE PRECISION, calmar DOUBLE PRECISION, trades INTEGER, win_rate DOUBLE PRECISION,
  profit_factor DOUBLE PRECISION, exposure DOUBLE PRECISION,
  warnings JSONB NOT NULL DEFAULT '[]',
  artifacts JSONB NOT NULL,                        -- {"trades": {"key": "results/7/run_x/trades.csv", "sha256": "...", "rows": 27}, ...}
  engine TEXT NOT NULL, engine_version TEXT NOT NULL
);
CREATE INDEX ix_rr_owner_sharpe ON run_results(owner_id, sharpe);

CREATE TABLE exports (
  id TEXT PRIMARY KEY,                             -- 'exp_' + ulid
  owner_id BIGINT NOT NULL REFERENCES users(id),
  run_id TEXT REFERENCES runs(id), optimization_id TEXT, comparison_id TEXT,
  format TEXT NOT NULL,                            -- xlsx | pdf | html | csv_zip
  template_version TEXT NOT NULL, status TEXT NOT NULL, artifact_key TEXT, sha256 TEXT, bytes BIGINT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Optimizations -------------------------------------------------------------
CREATE TABLE optimizations (
  id TEXT PRIMARY KEY,                             -- 'opt_' + ulid
  owner_id BIGINT NOT NULL REFERENCES users(id), job_id TEXT REFERENCES jobs(id),
  strategy_version_id TEXT NOT NULL REFERENCES strategy_versions(id),
  definition JSONB NOT NULL,                       -- space overrides, method, objective, constraints, validation, budget, seed
  run_config JSONB NOT NULL, manifest JSONB NOT NULL,
  status TEXT NOT NULL, trials_total INTEGER, trials_done INTEGER NOT NULL DEFAULT 0,
  best_trial_id TEXT, overfit JSONB,               -- badge level + fired rules + DSR, WFE, PBO
  optuna_study_name TEXT NOT NULL,                 -- in RDBStorage (schema 'optuna')
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(), finished_at TIMESTAMPTZ
);
CREATE TABLE optimization_trials (
  id TEXT PRIMARY KEY,                             -- 'trl_' + ulid
  optimization_id TEXT NOT NULL REFERENCES optimizations(id),
  optuna_number INTEGER NOT NULL, fold INTEGER,
  segment TEXT NOT NULL,                           -- is | oos | holdout | neighborhood
  params JSONB NOT NULL, metrics JSONB NOT NULL,
  objective DOUBLE PRECISION, robust_score DOUBLE PRECISION, feasible BOOLEAN NOT NULL,
  full_run_id TEXT REFERENCES runs(id),
  duration_ms INTEGER, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE NULLS NOT DISTINCT (optimization_id, optuna_number, fold, segment)
);
CREATE INDEX ix_trials_rank ON optimization_trials(optimization_id, feasible, objective DESC);
CREATE TABLE wf_folds (
  optimization_id TEXT REFERENCES optimizations(id), fold INTEGER,
  is_start DATE, is_end DATE, oos_start DATE, oos_end DATE,
  best_params JSONB, is_metrics JSONB, oos_metrics JSONB,
  PRIMARY KEY (optimization_id, fold)
);

-- Comparisons, idempotency, usage, audit ----------------------------------------
CREATE TABLE comparisons (
  id TEXT PRIMARY KEY, owner_id BIGINT NOT NULL REFERENCES users(id), name TEXT,
  run_ids TEXT[] NOT NULL, options JSONB NOT NULL DEFAULT '{}', created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE idempotency_keys (
  owner_id BIGINT NOT NULL, key TEXT NOT NULL, request_hash TEXT NOT NULL,
  response_status INTEGER, response JSONB, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (owner_id, key)                      -- purged after 24h by a periodic task
);
CREATE TABLE usage_daily (
  owner_id BIGINT NOT NULL, day DATE NOT NULL,
  cpu_seconds REAL NOT NULL DEFAULT 0, runs INTEGER NOT NULL DEFAULT 0, trials INTEGER NOT NULL DEFAULT 0,
  exports INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (owner_id, day)
);
CREATE TABLE audit_log (
  id BIGSERIAL PRIMARY KEY, owner_id BIGINT, actor TEXT, action TEXT, target TEXT, detail JSONB,
  ip INET, ts TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

---

## 9. API design

### 9.1 Conventions

- **Base:** `https://<beta-host>/v1` (`http://localhost:8765/v1` in development). URL-major versioning (`/v1`). Within v1 only additive changes are allowed. A breaking change means `/v2`, and v1 keeps running for at least 12 months after v2 GA. Every response carries `Stratify-Version: 1.x.y`.
- **Format:** JSON. Timestamps are ISO-8601 UTC. IDs are prefixed ULIDs (`stg_`, `stv_`, `run_`, `opt_`, `job_`, `trl_`, `cmp_`). Money values are numbers in account currency.
- **Self-describing:** `GET /openapi.json` (OpenAPI 3.1, generated by FastAPI from Pydantic models), `GET /v1/schemas/strategy/1` (JSON Schema), `GET /v1/catalog` (indicators, operators, metrics, objectives, timeframes, providers), and `/docs` (Swagger UI) and `/redoc`, all available offline.
- **Strict validation:** unknown fields are rejected (`extra="forbid"`). Type coercion is strict. Every error points to a JSON path.
- **Pagination:** cursor-based (`?limit=50&cursor=...`), with the response containing `next_cursor`.
- **Filtering (History):** `?q=` uses a small filter language (`sharpe>1 AND tag:momentum AND symbol:SPY AND created>2026-10-01`), parsed by the same Lark infrastructure.
- **Auth:** session cookie (GUI) or `Authorization: Bearer sk_...` (programmatic). See §9.6.
- **Idempotency:** every `POST` that creates something accepts an `Idempotency-Key` header. A repeat with the same key and the same body returns the original response. Same key with a different body returns `409 idempotency_conflict`.
- **Rate limits:** headers `RateLimit-Limit`, `RateLimit-Remaining`, `RateLimit-Reset` are emitted from day one, backed by the per-user quotas in §3.4. The limiter is pluggable, so public-launch plans can set different limits. Responses use `429` with `Retry-After`.

### 9.2 Endpoints

| Area | Method & path | Purpose |
|------|---------------|---------|
| **Meta** | `GET /v1/health` · `GET /v1/version` | Liveness, versions of the app, engine, and schema |
| | `GET /v1/catalog` · `/v1/catalog/indicators[/{fn}]` · `/v1/catalog/operators` · `/v1/catalog/metrics` · `/v1/catalog/timeframes` | Machine-readable catalogs (§9.5) |
| | `GET /v1/schemas/strategy/{major}` · `/v1/schemas/run-config/{major}` · `/v1/schemas/optimization/{major}` | JSON Schemas |
| **Presets** | `GET /v1/presets` · `GET /v1/presets/{id}` (spec + tutorial markdown) | |
| **Strategies** | `GET /v1/strategies` · `POST /v1/strategies` (body: `{spec}` or `{from_preset}` or `{from_version}`) | List and create |
| | `GET /v1/strategies/{id}` · `PATCH /v1/strategies/{id}` (name, tags, archive) · `DELETE` (soft) | |
| | `GET /v1/strategies/{id}/versions` · `POST /v1/strategies/{id}/versions` (new immutable version) · `GET .../versions/{n}` | Versioning |
| | `GET /v1/strategies/{id}/versions/{a}/diff/{b}` | Structured spec diff |
| | `POST /v1/strategies:validate` | Validate a spec (+ optional params and run config) without saving. Returns errors **and** derived info (warm-up bars, timeframes used, resolved parameter space size). |
| | `POST /v1/strategies:parse-formula` | Formula string → AST (powers the GUI and agents) |
| | `POST /v1/strategies/{id}/versions/{n}:preview-signals` | Signals only, no engine. Fast feedback for the builder chart. |
| **Backtests** | `POST /v1/backtests` | Run one backtest (one symbol, or a portfolio). `?wait=<seconds≤120>` makes it synchronous when it finishes in time, else returns `202` |
| | `POST /v1/backtests:batch` | Universe / per-symbol batch. Returns `batch_id` plus per-symbol run IDs |
| **Runs** | `GET /v1/runs` (filter, search, sort) · `GET /v1/runs/{id}` · `PATCH` (label, notes, tags, star) · `DELETE` | History |
| | `GET /v1/runs/{id}/report` (`?sections=summary,metrics,trades,equity`) | Full structured report (JSON) |
| | `POST /v1/runs/{id}/exports` (`{"format": "xlsx"\|"pdf"\|"html"\|"csv_zip"}`) → `202 {export_id}` · `GET /v1/exports/{id}` (status + download URL) | Generated report files (§11.5), built by a worker and cached |
| | `GET /v1/runs/{id}/trades` · `/equity` · `/fills` · `/orders` · `/monthly-returns` (`?format=json\|csv`) | Raw artifacts. CSV streams the stored file unchanged. |
| | `POST /v1/runs/{id}:rerun` (`{"data_snapshot":"latest"\|"same"}`) · `POST /v1/runs/{id}:clone-to-strategy` | Reproduce or fork |
| **Optimizations** | `POST /v1/optimizations` · `GET /v1/optimizations[/{id}]` | Always async |
| | `GET /v1/optimizations/{id}/trials` (sort, filter, `feasible=true`) · `/heatmap?x=fast&y=slow&agg=best\|median` · `/importance` · `/folds` | |
| | `POST /v1/optimizations/{id}:cancel` · `:resume` · `POST /v1/optimizations/{id}/trials/{tid}:promote` | Promotion creates a strategy version and a full run |
| **Comparisons** | `POST /v1/comparisons` (`{run_ids, align:"common_range", normalize:true}`) · `GET /v1/comparisons/{id}` | Overlaid equity, metric table, correlation matrix |
| **Jobs** | `GET /v1/jobs/{id}` · `GET /v1/jobs/{id}/events` (SSE) · `POST /v1/jobs/{id}:cancel` | Uniform async handling |
| **Data** | `GET /v1/symbols?q=` · `GET /v1/symbols/{id}` · `GET /v1/universes` · `GET /v1/data/coverage` · `POST /v1/data:sync` · `POST /v1/data:import-csv` · `GET /v1/providers` | |
| **Keys** | `GET /v1/api-keys` · `POST /v1/api-keys` (secret returned **once**) · `DELETE /v1/api-keys/{id}` | |

### 9.3 Examples

**Run a backtest synchronously (agent-style):**

```http
POST /v1/backtests?wait=60
Authorization: Bearer sk_local_9fA...
Idempotency-Key: 6f1c2f4e-agent-task-17
Content-Type: application/json

{
  "strategy_version_id": "stv_01JC8Z3S7Q0Y4M7K",
  "params": { "fast": 20, "slow": 100 },
  "run_config": {
    "symbols": ["SPY"], "start": "2010-01-01", "end": "2026-10-31",
    "initial_capital": 100000, "benchmark": "SPY",
    "costs": { "commission": { "model": "per_share", "rate": 0.005, "min": 1.0 }, "slippage_bps": 5 },
    "fill_timing": "next_open", "seed": 42
  }
}
```

```json
{
  "run_id": "run_01JC8Z6B9T2W",
  "status": "succeeded",
  "strategy": { "id": "stg_01JC8Z...", "version": 3, "spec_hash": "sha256:4be1..." },
  "summary": {
    "period": { "start": "2010-01-04", "end": "2026-10-30", "bars": 4232 },
    "total_return": 2.418, "cagr": 0.0757, "sharpe": 0.81, "sortino": 1.12,
    "max_drawdown": -0.214, "max_drawdown_duration_days": 412, "calmar": 0.35,
    "volatility_ann": 0.098, "trades": 27, "win_rate": 0.556, "profit_factor": 2.31,
    "expectancy": 0.0412, "exposure": 0.71,
    "benchmark": { "symbol": "SPY", "total_return": 4.92, "cagr": 0.0995, "sharpe": 0.84, "alpha_ann": -0.006, "beta": 0.61 }
  },
  "warnings": [
    { "code": "W_AMBIGUOUS_BARS", "message": "2 trades had stop and target touched within the same bar; outcome follows the engine's adaptive OHLC path heuristic.", "count": 2 }
  ],
  "assumptions": { "fill_timing": "next_open", "adjustment": "total_return", "engine": "nautilus_trader 2.0.0", "intrabar_path": "adaptive_high_low" },
  "manifest": { "data_snapshots": ["snap_01JC7...:sha256:9c2..."], "seed": 42, "stratify": "0.3.0" },
  "links": { "self": "/v1/runs/run_01JC8Z6B9T2W", "report": "/v1/runs/run_01JC8Z6B9T2W/report", "trades_csv": "/v1/runs/run_01JC8Z6B9T2W/trades?format=csv", "gui": "https://<beta-host>/runs/run_01JC8Z6B9T2W" }
}
```

**Async flow (large job):**

```mermaid
sequenceDiagram
    participant C as Client
    participant A as API
    C->>A: POST /v1/optimizations {...} (Idempotency-Key)
    A-->>C: 202 {optimization_id, job_id, status:"queued", links.events}
    loop until terminal
        C->>A: GET /v1/jobs/{job_id}  (or subscribe SSE /events)
        A-->>C: {status:"running", progress:0.42, eta_s:310, best:{objective:1.31}}
    end
    C->>A: GET /v1/optimizations/{id}/trials?feasible=true&limit=10
    A-->>C: ranked trials + overfit_assessment
```

Polling responses include a `Retry-After` hint (default 2s). Terminal statuses are `succeeded`, `failed`, `cancelled`, and `interrupted`.

### 9.4 Error model (RFC 9457 `application/problem+json`)

```json
{
  "type": "https://docs.stratify.dev/errors/validation_error",
  "title": "Strategy spec is invalid",
  "status": 422,
  "code": "validation_error",
  "detail": "2 problems found in the strategy spec.",
  "errors": [
    {
      "loc": ["rules", "long_entry", "all", 1, "right", "param"],
      "node_id": "e2",
      "code": "unknown_parameter",
      "message": "Parameter 'rsi_lo' is not declared.",
      "hint": "Declared parameters: trend_len, rsi_low, rsi_exit. Did you mean 'rsi_low'?"
    },
    {
      "loc": ["indicators", 0, "params", "length"],
      "code": "out_of_range",
      "message": "EMA.length must be between 2 and 1000; got 1.",
      "hint": "See GET /v1/catalog/indicators/EMA for parameter ranges."
    }
  ],
  "request_id": "req_01JC90..."
}
```

| HTTP | `code` examples |
|------|-----------------|
| 400 | `malformed_json`, `invalid_query` |
| 401 / 403 | `missing_api_key`, `invalid_api_key`, `insufficient_scope` |
| 404 | `not_found` (with `resource` and `id`) |
| 409 | `idempotency_conflict`, `version_conflict`, `job_not_cancellable` |
| 422 | `validation_error` (spec / params / run config), `unknown_symbol`, `insufficient_history` (with the available range), `lookahead_forbidden` (e.g. negative shift) |
| 424 | `data_unavailable` (with the list of missing ranges and the `POST /v1/data:sync` body to fix it) |
| 429 | `quota_exceeded` (concurrent jobs, trials, or daily compute budget; with the limit and when it resets) |
| 429 | `rate_limited` |
| 500 | `internal_error` (with `request_id`; logs have details) |
| 503 | `engine_unavailable`, `queue_full` |

Errors are written for agents: every error has a stable `code`, a precise `loc`, and a `hint` that says how to fix it.

### 9.5 Catalog entry example

```json
{
  "fn": "BBANDS",
  "category": "volatility",
  "title": "Bollinger Bands",
  "description": "Moving average with bands k standard deviations above and below.",
  "inputs": [ { "name": "source", "default": "close", "kind": "series" } ],
  "params": [
    { "name": "length", "type": "int",   "default": 20,  "min": 2,   "max": 1000 },
    { "name": "std_up", "type": "float", "default": 2.0, "min": 0.1, "max": 10 },
    { "name": "std_dn", "type": "float", "default": 2.0, "min": 0.1, "max": 10 },
    { "name": "ma_type","type": "choice","default": "SMA", "choices": ["SMA","EMA","WMA"] }
  ],
  "outputs": ["upper", "middle", "lower"],
  "warmup": "length - 1",
  "backend": "talib.BBANDS",
  "causality_verified": "2026-11-01 (stratify 0.3.0, ta-lib 0.8.3)",
  "example": { "id": "bb", "fn": "BBANDS", "inputs": { "source": "close" }, "params": { "length": 20 } }
}
```

### 9.6 Authentication and keys

- **GUI users:** sign in with OIDC (Google or GitHub) via Authlib. During the beta, only emails in `invites` can sign in, and the invite's `cohort` (`internal` or `external`) gates which data providers they can use (§7.7). Sessions are server-side: an opaque token in an `HttpOnly; Secure; SameSite=Lax` cookie, with only its hash stored. State-changing requests require a CSRF token (double-submit). Sessions expire after 14 days, sliding.
- **Programmatic access:** per-user API keys sent as `Authorization: Bearer sk_live_...`, created in Settings. The secret is shown once. Format: `sk_<env>_<base62(32 bytes)>`. Only the SHA-256 is stored, which is appropriate for high-entropy secrets. Scopes: `read`, `write`, `run`. Keys support expiry and revocation, and `last_used_at` is tracked. The SDK and MCP server read the key from `STRATIFY_API_KEY`.
- **Admins** (role `admin`) manage invites and see queue health. Admins have no access to other users' strategies or runs through the API. Support access is a separate, audited impersonation path (Phase 4).
- **Transport:** HTTPS only (Caddy), with HSTS. CORS allows only the app's own origin, so third-party sites cannot call the API with a user's cookies.

### 9.7 Python SDK and MCP server: recommendation

**Ship both.** Both are thin and share the Pydantic models from `stratify.spec`, so they cannot drift from the API.

- **Python SDK (`stratify.client`, MVP):** a typed client (`httpx`, BSD) with `StratifyClient().backtest(spec_or_id, params, run_config, wait=True) -> RunResult`, spec builder helpers (`Strategy().indicator("fast", "SMA", length=P("fast"))...`), and pandas accessors for equity and trades. Agents writing Python use it directly.
- **MCP server (`stratify-mcp`, Phase 2):** built with the official `mcp` SDK (MIT). It runs on the agent's machine (stdio transport) and calls the hosted API with the user's API key. A remote MCP endpoint (streamable HTTP) on the server can come later. Tools: `list_catalog`, `get_strategy_schema`, `validate_strategy`, `create_strategy`, `run_backtest` (returns the compact summary), `get_report_section`, `start_optimization`, `get_job_status`, `compare_runs`, `search_history`. Resources: preset specs and tutorials. MCP gives agents discovery and argument schemas without any custom prompting. **Why both:** MCP serves agent hosts that support it, and the SDK covers scripts and notebooks. REST plus OpenAPI remains the source of truth.

---

## 10. GUI design

### 10.1 Screen list

| # | Screen | Purpose |
|---|--------|---------|
| S0 | **Sign-in** | OIDC (Google or GitHub). Invite-only during the beta. |
| S1 | **Home / Dashboard** | Recent runs, running jobs, quick actions, and a first-run onboarding checklist |
| S2 | **Preset Gallery** | Cards with mini equity sparkline, description, difficulty, and "Use this preset" |
| S3 | **Strategies list** | Search, tags, last run, versions |
| S4 | **Strategy Builder** | Visual and formula editing, parameters, live signal preview, versions |
| S5 | **Run setup (drawer)** | Symbols or universe, dates, timeframe, capital, costs, fill timing |
| S6 | **Backtest Report** | Tabs: Overview · Trades · Returns · Risk · Assumptions |
| S7 | **Optimization setup** | Space, method, objective, constraints, validation, budget |
| S8 | **Optimization results** | Ranked table, heatmap, parallel coordinates, WFO, stability, promote |
| S9 | **History** | Filterable table of all runs and optimizations, multi-select to compare |
| S10 | **Compare** | Overlaid equity, metric table, correlation, drawdowns |
| S11 | **Data manager** | Coverage, sync requests, CSV import of the user's own data, data licensing notices |
| S12 | **Settings** | Defaults (costs, fill timing), API keys, usage and quotas, about and licenses |
| S13 | **Admin** (admins only) | Invites, users, job queue, worker health, data sync status |

### 10.2 Strategy builder: interaction model

**Layout**

```
┌──────────────────────────────────────────────────────────────────────────────────────────────┐
│ ◀ Strategies / SMA Crossover   v3 ▾  ● unsaved      [Validate ✓] [Save version] [Run ▶] [⋯]  │
├──────────────────┬───────────────────────────────────────────────┬───────────────────────────┤
│ BUILDING BLOCKS  │  [ Visual ]  [ Formula ]  [ JSON ]             │ PARAMETERS                │
│ 🔍 search…        │                                               │ fast   [ 20 ]━━●━━━ 5..100│
│ ▸ Price fields   │  INDICATORS                         [+ Add]   │        step 5  ☑ optimize │
│ ▸ Trend          │  ┌ sma_fast  SMA(close, $fast)   1d    ⋮ ┐    │ slow   [100]━━━━●━ 20..300│
│ ▸ Momentum       │  └ sma_slow  SMA(close, $slow)   1d    ⋮ ┘    │ sl_pct [0.10]━●━━━ .02..20│
│ ▸ Volatility     │                                               │ + Add parameter           │
│ ▸ Volume         │  LONG ENTRY                                   │ Constraints: fast < slow  │
│ ▸ Derived series │  ┌ ALL of ▾ ─────────────────────────────┐    ├───────────────────────────┤
│ ▸ Operators      │  │ [sma_fast ▾] [crosses above ▾] [sma_slow ▾]│ │ TUTORIAL (preset)        │
│ ▸ Parameters     │  │ + condition   + group                 │    │ Step 2/5: The entry rule │
│                  │  └───────────────────────────────────────┘    │ fires when… [highlight]  │
│ (drag onto rules)│  LONG EXIT                                    │                           │
│                  │  ┌ [sma_fast] [crosses below] [sma_slow] ┐    │                           │
│                  │  SHORT ENTRY / EXIT   (disabled: shorts off)  │                           │
│                  │  RISK  SL 10% · TP – · Trail – · [edit]       │                           │
│                  │  SIZING  95% equity · whole shares [edit]     │                           │
├──────────────────┴───────────────────────────────────────────────┴───────────────────────────┤
│ PREVIEW  SPY ▾ 1d ▾ 2018–2026 ▾   ▲ entry ▼ exit markers · indicator overlays · 14 signals   │
│ ┌──────────────────────────────────────────────────────────────────────────────────────────┐ │
│ │  candlesticks + sma_fast/sma_slow lines + ▲▼ markers (Lightweight Charts)                │ │
│ └──────────────────────────────────────────────────────────────────────────────────────────┘ │
└──────────────────────────────────────────────────────────────────────────────────────────────┘
```

**Interactions**

1. **Add an indicator.** Click "+ Add", or drag from Building Blocks. The picker is grouped by category and searchable, with a description and default parameters shown. A parameter field can toggle between **literal** and **parameter** (a `{x}` icon). Choosing "parameter" creates or links a parameter in the right panel with the catalog's range as its default.
2. **Build conditions.** Each rule is a react-querybuilder tree. A leaf is `[operand] [operator] [operand]`. The operand picker lists price fields, indicator outputs (`bb.upper`), derived series, parameters, and constants, each with a timeframe chip (`1d ▾`) to select a different timeframe. Choosing an extra timeframe adds it to `data.extra_timeframes` automatically. Group nodes toggle ALL / ANY / NOT. Drag handles reorder conditions and move them between groups (dnd-kit).
3. **Shift and lookback.** Each operand has an optional "bars ago" stepper with a minimum of 0. The UI cannot express negative values.
4. **Formula mode.** A CodeMirror editor with autocomplete from the catalog, inline parse errors (from `POST /strategies:parse-formula`), and hover docs. Switching tabs converts formula ↔ tree through the shared AST, losslessly: formula leaves that the visual builder cannot represent show as a "formula block" in the tree.
5. **JSON mode.** A read/write editor with JSON Schema validation, for power users and for pasting specs from agents.
6. **Live validation.** Debounced `POST /strategies:validate` on every change. Errors show inline on the exact node (matched by `node_id`) and in a problems list. *Run* is disabled while there are errors.
7. **Live signal preview.** `:preview-signals` runs only the compiler (no engine) on a chosen symbol, and draws entry and exit markers plus indicator overlays. This gives the "does my rule do what I think?" feedback loop in under a second. Clicking a marker shows which conditions were true (an explanation trace per node).
8. **Versions.** "Save version" creates an immutable version with a change note. The version dropdown shows history and diffs (spec diff rendered as a tree diff). Editing a past version forks from it.
9. **Risk and sizing editors.** Modal forms with plain-language summaries ("Exit if price falls 10% below entry").
10. **Templates and snippets.** Common rule fragments ("price above N-day MA", "RSI oversold") can be dropped in as pre-built groups.

### 10.3 Run setup drawer

```
┌ Run backtest ───────────────────────────────────────────────┐
│ Symbols   [SPY ×] [QQQ ×] [+ add]   or Universe [none ▾]     │
│ Mode      (•) Each symbol separately  ( ) One portfolio      │
│ Period    [2010-01-01] → [2026-10-31]   Timeframe [1d ▾]     │
│ Capital   [100,000] USD     Benchmark [SPY]                  │
│ Costs     Commission [per share ▾] 0.005 min 1.00            │
│           Slippage [5] bps  Spread [0] bps                   │
│ Fills     (•) Next bar open  ( ) Signal bar close   ⓘ        │
│ Data      ✓ cached 2010–2026  ·  source: yfinance ⓘ          │
│ Seed      [42]                                               │
│                              [Cancel]  [Run in background ▶] │
└──────────────────────────────────────────────────────────────┘
```

### 10.4 Backtest report layout

```
┌ Report · SMA Crossover v3 · SPY · 1d · 2010-01-04 → 2026-10-30 · run_01JC8Z…  [Re-run][Clone][Export ▾: Excel · PDF · CSV · HTML] ┐
│ ⚠ 2 warnings  ·  Assumptions: next-open fills · total-return adj. · 5 bps slip · $0.005/sh          │
├─ Overview ─ Trades ─ Returns ─ Risk ─ Rolling ─ Assumptions ───────────────────────────────────────┤
│ ┌KPI cards──────────────────────────────────────────────────────────────────────────────────────┐ │
│ │ CAGR 7.6% (SPY 9.9%) │ Sharpe 0.81 │ Max DD −21.4% │ Trades 27 │ Win 55.6% │ PF 2.31 │ Exp. 71% │ │
│ └───────────────────────────────────────────────────────────────────────────────────────────────┘ │
│ Equity curve (log toggle) — strategy vs benchmark                                                 │
│ ┌──────────────────────────────────────────────────────────────────────────────────────────────┐  │
│ └──────────────────────────────────────────────────────────────────────────────────────────────┘  │
│ Underwater (drawdown) chart                                                                       │
│ ┌──────────────────────────────────────────────────────────────────────────────────────────────┐  │
│ └──────────────────────────────────────────────────────────────────────────────────────────────┘  │
│ ┌ Monthly returns heatmap (yr × month) ┐ ┌ Full metrics table (grouped: Returns/Risk/Trades/Bench) ┐│
│ └──────────────────────────────────────┘ └──────────────────────────────────────────────────────────┘│
└────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

- **Trades tab:** a price chart with entry and exit markers connected by lines (green or red by PnL) and stop and target levels for the selected trade, plus an AG Grid trade list (entry/exit time and price, qty, PnL, return, bars held, exit reason, MAE/MFE). Clicking a row zooms the chart to that trade.
- **Returns tab:** returns distribution histogram with a normal overlay, yearly returns bars vs. benchmark, and a monthly heatmap.
- **Risk tab:** drawdown table (top 10: depth, start, trough, recovery, duration), rolling volatility, and beta.
- **Rolling tab:** rolling Sharpe, return, and drawdown with a selectable window.
- **Assumptions tab:** the full execution model (§5.5 table filled with the run's values), data provenance (provider, snapshot hash, license note), library versions, seed, and warnings. **Always visible, never hidden.**

### 10.5 Optimization setup and results

```
┌ Optimize · SMA Crossover v3 ───────────────────────────────────────────────────────────┐
│ SEARCH SPACE                         │ METHOD   (•) Bayesian (TPE)  ( ) Grid  ( ) Random │
│ ☑ fast   5 → 100  step 5   (20 vals) │ Budget   [300] trials   Workers [7]   Seed [42]    │
│ ☑ slow  20 → 300  step 10  (29 vals) │ Grid size would be 580 · est. 6 min                 │
│ ☐ sl_pct pinned at 0.10              │ OBJECTIVE  [Sharpe ▾]  maximize                     │
│ Constraint: fast < slow              │ CONSTRAINTS  Max DD ≤ [25]%   Trades ≥ [30]   [+]   │
├──────────────────────────────────────┴─────────────────────────────────────────────────┤
│ VALIDATION  ( ) None ⚠   ( ) Holdout 70/30   (•) Walk-forward [5] folds [anchored ▾]     │
│             ☐ Locked final holdout 2025-01-01 → 2026-10-31                             │
│ ROBUSTNESS  ☑ Neighborhood stability for top [10]   ☑ Deflated Sharpe                   │
│                                                        [Cancel] [Start optimization ▶] │
└────────────────────────────────────────────────────────────────────────────────────────┘

┌ Optimization opt_01JC9… · running 142/300 · ETA 3m · best Sharpe 1.12 ──── [Cancel] ───┐
│ 🟠 CAUTION: OOS Sharpe is 61% of IS · DSR 0.72 · details ▸                            │
├─ Ranked ─ Heatmap ─ Parallel coords ─ Importance ─ Walk-forward ─ Stability ─ Convergence ┤
│ # │ fast │ slow │ Sharpe IS │ Sharpe OOS │ Robust │ MaxDD │ Trades │ Feasible │ [Promote] │
│ 1 │  15  │ 120  │   1.12    │   0.71     │  0.94  │ −18%  │   34   │    ✓     │    ☆      │
│ 2 │  20  │ 110  │   1.09    │   0.78     │  1.01  │ −17%  │   31   │    ✓     │    ☆      │
│ … heatmap fast×slow (Plotly), selected cell ↔ table row sync                           │
└────────────────────────────────────────────────────────────────────────────────────────┘
```

### 10.6 History and comparison

```
┌ History ─────────────────────────────────────────────────────────────────────────────────┐
│ 🔍 sharpe>1 AND tag:momentum AND created>2026-10-01          [Backtests ▾] [Columns ▾]   │
│ ☐ │ ★ │ Run      │ Strategy (ver) │ Symbols │ TF │ Period    │ CAGR │ Sharpe │ MaxDD │ When │
│ ☑ │ ★ │ run_…6B9 │ SMA Cross v3   │ SPY     │ 1d │ 2010–2026 │ 7.6% │ 0.81   │ −21%  │ 2h   │
│ ☑ │   │ run_…7C1 │ RSI MR v2      │ SPY     │ 1d │ 2010–2026 │ 6.1% │ 0.92   │ −14%  │ 1d   │
│ [Compare (2)] [Re-run] [Clone] [Export CSV] [Delete]                                      │
└──────────────────────────────────────────────────────────────────────────────────────────┘

┌ Compare · 2 runs · aligned to common range 2010-01-04 → 2026-10-30 · normalized to 100 ──┐
│ Overlaid equity curves (+ benchmark)        │ Correlation of daily returns (matrix)      │
│ Overlaid drawdowns                           │ Metric table: rows=metrics, cols=runs,     │
│                                              │ best value per row highlighted             │
│ Spec diff (if same strategy, different versions) · Param diff · Assumption diff ⚠        │
└──────────────────────────────────────────────────────────────────────────────────────────┘
```

The comparison view **flags assumption mismatches**, such as different cost models or fill timing between runs. Without that flag, comparisons would be misleading.

---

## 11. Reporting and metrics spec

**Conventions.** NautilusTrader's analysis crate also implements CAGR, Calmar, Sortino, omega, tail ratio, VaR, expected shortfall, ulcer index, alpha, beta, capture ratios, and tracking error (`crates/analysis/src/statistics/`, checked 2026-11-01). We use them as a **third independent cross-check** for return metrics, but only from NautilusTrader 2.0 with `equity_curve=True` and 365-day annualization; in 1.231 its return statistics are computed from the cash balance and must not be used (§5.11). Returns are simple period returns of the equity series sampled at the base timeframe and **resampled to daily** for return-based ratios (intraday runs are aggregated to daily). The annualization factor is 252 for equities and 365 for crypto. The risk-free rate is configurable (default 0), and when set it is converted to a per-period rate. Library sources: **E** = empyrical-reloaded, **N** = NautilusTrader `PortfolioAnalyzer` / reports, **Q** = quantstats (cross-check only), **C** = custom (isolated in `metrics/custom.py`, tested).

### 11.1 Return and risk metrics

| Key | Definition | Source | Cross-check |
|-----|------------|--------|-------------|
| `total_return` | `equity_end / equity_start − 1` | E `cum_returns_final` | Q, N |
| `cagr` | `(1+total_return)^(1/years) − 1`, where years = calendar days / 365.25 | E `annual_return` (uses periods per year; we pass the daily series) | Q `cagr` (documented convention difference, see §12.4) |
| `volatility_ann` | stdev of daily returns × √252 | E `annual_volatility` | Q |
| `sharpe` | mean(excess daily) / stdev(daily) × √252 | E `sharpe_ratio` | Q, N `SharpeRatio` |
| `sortino` | mean(excess) / downside deviation × √252 | E `sortino_ratio` | Q, N |
| `max_drawdown` | min over t of `equity_t / max_{s≤t} equity_s − 1` | E `max_drawdown` | Q, N |
| `max_drawdown_duration_days` | Longest peak-to-recovery span (or peak to end if not recovered) | Q `drawdown_details` (canonical for duration) | C (independent re-computation in tests) |
| `calmar` | `cagr / |max_drawdown|` | E `calmar_ratio` | Q |
| `omega` | Omega ratio at threshold 0 | E `omega_ratio` | Q |
| `tail_ratio` | 95th percentile / |5th percentile| of returns | E `tail_ratio` | Q |
| `value_at_risk_95` | Historical 5% quantile of daily returns | E `value_at_risk` | Q |
| `cvar_95` | Mean of returns ≤ VaR | E `conditional_value_at_risk` | Q |
| `skew`, `kurtosis` | Of daily returns | scipy via E helpers | Q |
| `stability` | R² of a linear fit to cumulative log returns | E `stability_of_timeseries` | — |
| `ulcer_index`, `ulcer_performance_index` | RMS of percentage drawdowns; excess return / UI | Q | C |
| `best_day`, `worst_day`, `best_month`, `worst_month` | Extremes of daily and monthly returns | Q | — |

### 11.2 Benchmark-relative metrics

| Key | Definition | Source |
|-----|------------|--------|
| `alpha_ann`, `beta` | CAPM regression of daily strategy returns on benchmark returns | E `alpha_beta` |
| `correlation` | Pearson correlation of daily returns | pandas |
| `information_ratio` | mean(active return) / tracking error, annualized | Q `information_ratio` |
| `up_capture`, `down_capture` | Capture ratios vs. benchmark | E `up_capture` / `down_capture` |
| `excess_cagr` | `cagr − benchmark_cagr` | C (trivial arithmetic) |

### 11.3 Trade metrics

| Key | Definition | Source |
|-----|------------|--------|
| `trades` | Number of closed round trips | N positions report |
| `win_rate` | winners / trades (PnL net of fees > 0) | N `WinRate` |
| `profit_factor` | Σ winning PnL / |Σ losing PnL| | N `ProfitFactor` |
| `expectancy` | Mean PnL per trade (currency) and per-trade return (%) | N `Expectancy` (currency); return version C |
| `avg_win`, `avg_loss` | Mean PnL of winners and losers | N winner/loser average statistics (`winner_avg`, `loser_avg`) |
| `max_win`, `max_loss` | Extremes | N `winner_max` / `loser_max` statistics |
| `payoff_ratio` | avg_win / |avg_loss| | C (arithmetic on N outputs) |
| `avg_bars_held`, `avg_holding_days` | Mean trade duration | C (from the trades table) |
| `max_consecutive_wins/losses` | Longest streaks | C |
| `sqn` | √n × mean(R) / stdev(R), per-trade returns | C (Van Tharp definition) |
| `long_ratio` | Share of long trades | N `LongRatio` |
| `exposure` | Fraction of base bars with a non-zero position (per symbol, averaged for batches) | C |
| `turnover_ann` | Σ |traded notional| / mean equity / years | C |
| `fees_total`, `fees_pct_of_pnl` | Total commissions and slippage cost | N fills report (commission) + C (slippage estimate vs. reference price) |
| `mae`, `mfe` (per trade) | Max adverse and favorable excursion during the trade, from bars | C |
| `ambiguous_bar_trades` | Trades where stop and target were both inside one bar | C |

### 11.4 Additional analyses (prioritized)

| Priority | Analysis | Value | Phase |
|----------|----------|-------|-------|
| P1 | **Rolling metrics** (Sharpe, volatility, return, beta over 63/126/252-day windows) | Shows regime dependence | 2 |
| P1 | **Drawdown table** (top 10 drawdowns with dates and durations) | Core risk understanding | MVP |
| P1 | **Per-symbol breakdown** for batches and portfolios (contribution to return) | Universe insight | 2 |
| P2 | **Monte Carlo trade resampling** (bootstrap trade order and trade subset, 1,000 paths → distributions of final equity and max DD, 5th/50th/95th percentiles) | "How bad could it plausibly get?" | 3 |
| P2 | **Exposure and time-in-market chart**, long/short split | Explains returns | 2 |
| P2 | **Trade analysis scatter** (MAE vs. final PnL, holding time vs. return) | Helps tune stops | 3 |
| P3 | **Regime analysis** (performance in bull/bear/high-volatility regimes, defined by benchmark 200-day MA and VIX-proxy volatility) | Robustness | 3 |
| P3 | **Cost sensitivity** (re-run at 0×, 1×, 2×, 3× costs) | Is the edge real after costs? | 3 |
| P3 | **Start-date sensitivity** (vary the start by ±N months) | Path dependence | 4 |

### 11.5 Report outputs

All exports are produced by an `export` job in a worker from the **stored CSV results plus `run_results.metrics`**, never by re-running the backtest. A report therefore always matches the run's files exactly. Generated files are cached under `exports/` and keyed by run and template version.

| Format | Contents | Built with |
|--------|----------|------------|
| **JSON** (API) | `GET /runs/{id}/report` → `{ summary, metrics{returns, risk, trades, benchmark}, series{equity, drawdown, benchmark}, tables{monthly_returns, yearly_returns, drawdowns, trades}, assumptions, warnings, manifest }`. `sections=` keeps agent payloads small. `?resolution=` downsamples series. | Pydantic |
| **CSV** | The stored files themselves (§7.5), individually or as `results.zip` with `manifest.json` and a `README.txt` that describes every column and includes the disclaimer | Polars |
| **Excel** (`.xlsx`) | Summary and trade log workbook (below) | **XlsxWriter** |
| **PDF** | Paginated report for reading and sharing (below) | **Typst** |
| **HTML** | Self-contained interactive report (embedded Plotly and data), viewable offline | Jinja2 |

#### Excel workbook

XlsxWriter (BSD-2, actively maintained, 3.3.1 released 2026-10-28) is chosen over openpyxl because it writes **native Excel tables, charts, and conditional formatting**, and it is fast for large trade logs. openpyxl is used only in tests, to read workbooks back.

| Sheet | Contents |
|-------|----------|
| **Summary** | Title block: strategy name and version, symbols, period, timeframe, run ID, generation time, and a link back to the run in the web app. A **KPI table** (strategy vs. benchmark: total return, CAGR, Sharpe, Sortino, max drawdown and duration, Calmar, volatility, trades, win rate, profit factor, expectancy, exposure). A **native Excel line chart** of equity vs. benchmark, and an area chart of drawdown. A warnings list. Key assumptions (fill timing, costs, adjustment, data source). The disclaimer. |
| **Trade Log** | An Excel **Table** (ListObject) named `Trades`, with one row per round trip and the same columns as `trades.csv`. Frozen header row and first column, autofilter on every column, banded rows. Proper number formats: prices `#,##0.00`, money in account currency, percentages `0.00%`, times as real Excel datetimes in **exchange-local time** (the timezone is named in the header). Conditional formatting colors net PnL green or red, and data bars show return %. A totals row (count, Σ net PnL, mean return, mean bars held). The `exit_reason` column is filterable, so users can, for example, see only stop-loss exits. Each header has a cell comment explaining the field. |
| **Monthly Returns** | A year × month grid with a 3-color scale, a yearly total column, and a benchmark yearly row underneath. |
| **Metrics** | Every metric from §11, with columns for value, benchmark, definition, and source (library or custom). |
| **Equity** | Daily rows: date, equity, cash, drawdown %, benchmark equity. Intraday runs are **downsampled to daily** to stay well below Excel's 1,048,576-row limit, with a note pointing to `equity.csv` for full resolution. |
| **Drawdowns** | Top-10 drawdowns: depth, peak date, trough date, recovery date, duration. |
| **Assumptions** | The full run configuration, execution model (§5.5), data provenance (provider, snapshot hash), library versions, seed, spec hash. |

Batch runs add a **Per Symbol** sheet with one row per symbol and its headline metrics, and the Trade Log gains a `symbol` filter. Optimization exports get their own workbook: **Trials** (all trials with parameters, objective, robust score, IS/OOS metrics, and feasibility as an Excel Table), **Walk-Forward** (folds), and **Best Parameters**.

**Safety:** workbooks are created with `{"strings_to_formulas": False, "strings_to_urls": False}`, and all user-supplied text (strategy names, labels, notes) is written with `write_string`. A name like `=HYPERLINK(...)` therefore stays inert text. The workbook contains no macros, external links, or live formulas, except the totals row and summary references to cells in the same workbook.

#### PDF via Typst

- **Engine:** the `typst` Python binding (typst-py, Apache-2.0) compiles in-process inside the worker. There is no CLI, TeX, or headless browser. Typst itself is Apache-2.0, actively developed, fast (sub-second compiles), and has a clean template language for paginated documents. *Rejected:* WeasyPrint (HTML/CSS paged layout is harder to control for multi-page tables) and ReportLab (imperative layout code).
- **Template:** `reports/templates/report.typ`, versioned (`template_version` is part of the export cache key). The worker writes `data.json` (the report JSON) and chart SVGs into a temporary directory and compiles `report.typ`, which reads them with `json()` and `image()`. **No user text is ever interpolated into Typst source**; it arrives only as JSON data. This rules out markup injection.
- **Charts:** rendered as **SVG with matplotlib** (equity vs. benchmark, drawdown, returns histogram, rolling Sharpe), using a shared style that matches the web app. *Rejected:* Plotly static export through Kaleido, because Kaleido 1.x requires a Chrome installation in the worker image.
- **Fonts:** open-licensed fonts (for example Inter and JetBrains Mono, OFL) are bundled in the package and passed via `font_paths`, so output is identical on every machine.
- **Layout:** (1) Summary page with KPI cards, equity chart, and key assumptions; (2) drawdown chart, top drawdowns, and the monthly returns heatmap as a native Typst table with colored cells; (3) the full metrics table, grouped; (4) the trade log as a Typst table with a header that repeats on each page (for more than 300 trades, the first and last 100 are shown, with a note pointing to the Excel or CSV export); (5) assumptions, data provenance, and the disclaimer. Every page has a footer with run ID, spec hash, generation date, and page X of Y.
- **Comparison and optimization PDFs** (Phase 3) reuse the same components.

---

## 12. Testing and validation strategy

Tooling: `pytest`, `pytest-xdist`, **Hypothesis** (MPL-2.0, test-only), `syrupy` (snapshot tests, MIT), `import-linter` (BSD), Playwright for GUI end-to-end tests (Apache-2.0). Tests are split into `tests/unit`, `tests/property`, `tests/causality`, `tests/crossval`, `tests/golden`, `tests/api`, and `tests/e2e`.

### 12.1 Test pyramid

| Layer | Scope | Examples |
|-------|-------|----------|
| **Unit** | Pure functions | Parameter resolution; formula parser (valid/invalid fixtures, negative shift rejected); each formula operator vs. a naïve reference loop; resampler; adjustment factors; per-share fee model; bps fill model; results normalization (fills → round trips); metric wrappers. |
| **Property-based (Hypothesis)** | Spec, compiler, data | *Spec round-trip:* `parse(serialize(spec)) == spec` and `canonicalize` is idempotent. *GUI AST ↔ formula round-trip* for generated trees. *Validator totality:* random JSON never crashes the validator (it returns either a valid model or a 422 with `loc`). *Resampling invariants:* resampled high = max of constituent highs, volume sums, no bar has `available_at` earlier than its last constituent. *Adjustment invariants:* adjusted returns equal raw returns except on ex-dates. |
| **Integration** | Compiler + Nautilus backend + store, against a real Postgres (testcontainers, Apache-2.0) | Each preset end-to-end on fixture data. Job cancel (abort), resume, and recovery after a worker is killed. With the network blocked by a socket fixture, runs complete from the cache and fail cleanly with `data_unavailable` when data is missing. |
| **Results files** | CSV writer/reader, Excel and PDF exporters | *CSV round-trip:* write → read with the declared schema → frames are identical (floats bit-exact, timestamps exact, nulls preserved), checked by a Hypothesis property test. *Excel:* reopen the workbook with openpyxl (MIT, test-only) and assert sheet names, the trade table's row count equals the CSV's, formats are numeric (not text), and no cell contains a formula built from user text. *PDF:* Typst compiles the template for every preset's golden run; pypdf (BSD) extracts text and checks it for KPIs, the disclaimer, and the run ID. *Injection:* strategy names and labels such as `=HYPERLINK(...)` come out inert in both CSV and Excel. |
| **Multi-tenancy** | Every endpoint | Automated IDOR test: user B gets `404` (not `403`, so IDs don't leak) for every resource of user A, across all routes listed in OpenAPI. |
| **API contract** | FastAPI app | Schemathesis (MIT) fuzzes all endpoints from the OpenAPI spec. Idempotency semantics. Error shape conforms to problem+json. Auth required; Host-header check. |
| **E2E GUI** | Playwright | Clone preset → run → report renders. Build a rule visually → formula tab shows the equivalent formula. Optimization start → cancel → resume. |

### 12.2 Accounting invariants (runtime + tests)

Asserted after **every** run in production, not only in tests. Failure marks the run `failed` with `E_ACCOUNTING_MISMATCH`.
- `final_equity == initial_capital + Σ realized_pnl − Σ commissions + unrealized_pnl` (tolerance: 1 cent × number of fills)
- `Σ trade.pnl` reconciles to Nautilus's realized PnL from the positions report
- No position quantity is negative in long-only runs. Cash never falls below 0 in cash accounts.
- Every fill timestamp ≥ the decision bar's `available_at` (+ 1 bar when `next_open`)

### 12.3 Look-ahead and leakage tests

| Test | Method | Applies to |
|------|--------|------------|
| **Truncation invariance (signals)** | For a random series and random cut points `t`: `compile(data[:t]).signals == compile(data).signals[:t]` | Every catalog indicator, operator, derived series, and preset. Hypothesis-generated random specs (depth ≤ 4). |
| **Truncation invariance (trades)** | `trades(run(data[:t]))` equals `trades(run(data))` restricted to trades **entered** before `t − 1` (exits may differ only for trades open at `t`) | Every preset, through the full engine |
| **Poison pill** | Set the bar at index `t` to an extreme value (1e9). Assert signals and indicators at indices `< t` are unchanged. | Indicators, MTF alignment |
| **MTF boundary** | Hourly base + daily filter. Make the day-D close the only value that flips the filter. Assert no hourly signal on day D depends on it, and that the first effect appears on the first hourly bar of day D+1. | `align.py` |
| **Permutation of the future** | Shuffle all data after `t`. Signals before `t` are identical. | Compiler |
| **Fill-timing** | A strategy that signals on every bar N must have fills at `close(N)` (`on_close`) or `open(N+1)` (`next_open`), and never at `open(N)` or earlier | Nautilus backend |
| **Warm-up** | Shift the start date by k bars. Signals after warm-up are identical. | Compiler |
| **Cross-symbol** | Insert a late-listed symbol and a missing-bar day. Assert no signal or rank on missing bars, and that other symbols' signals are unaffected. | Portfolio mode |
| **Random-walk overfitting sanity** | Optimize SMA crossover on 50 random-walk series. Mean OOS Sharpe ≈ 0 (|mean| < 0.15), and the overfit badge is 🟠 or 🔴 in ≥ 80% of cases. | Optimizer, safeguards |
| **Plugin admission** | The same truncation and poison tests run automatically when a user plugin loads | Plugins |

### 12.4 Cross-validation against a second, independent engine

`VectorbtBackend` (in `tests/crossval/backends/`, dev-only) implements the same `EngineBackend` protocol by mapping a `SignalPlan` to `vbt.Portfolio.from_signals(...)`. It uses the signal arrays shifted for `next_open` (`price=open`, entries shifted by 1), `sl_stop`, `tp_stop`, `sl_trail`, `fees`, `fixed_fees`, `slippage`, `size_type="percent"`, and `cash_sharing=True` for portfolios. `BtBackend` covers the rebalancing presets (Buy & Hold, Dual-Momentum).

**Golden cross-validation suite** (fixture data: 10 years of daily SPY, QQQ, TLT, GLD, EEM, and IWM, frozen in `tests/fixtures/` as Parquet, plus 1 year of hourly SPY for the MTF preset):

| Preset | Oracle | Must match exactly | Must match within tolerance |
|--------|--------|--------------------|-----------------------------|
| Buy & Hold | vectorbt, bt | Entry date | Final equity ±0.01% |
| SMA Crossover (no stop) | vectorbt | **Trade entry and exit timestamps, directions, count** | Fill prices ±1e-9 relative (zero slippage); equity curve max abs diff ≤ 0.05% of equity; Sharpe ±0.01; max DD ±0.001 |
| SMA Crossover (5 bps slip, $0.005/sh, min $1) | vectorbt | Trade timestamps | Equity ≤ 0.1%; fees total ±1% |
| RSI Mean Reversion | vectorbt | Trade timestamps | As above |
| Bollinger Breakout (with %-stop) | vectorbt | Trade timestamps **excluding ambiguous bars** | Equity ≤ 0.25% |
| MACD + trailing stop | vectorbt | Trade timestamps excluding ambiguous bars | Equity ≤ 0.5% (trailing ratchet semantics differ: see below) |
| Dual-Momentum Rotation | bt | Rebalance dates, holdings set | Equity ≤ 0.25% |
| Daily-Trend / Hourly-Entry (MTF) | vectorbt (with independently written MTF alignment in the test, using `vbt` resampling) | Trade timestamps | Equity ≤ 0.25% |

**Known differences between engines** are recorded in `tests/crossval/KNOWN_DIFFERENCES.md`. Each has an ID, an explanation, and how the test handles it:

| ID | Difference | Handling |
|----|-----------|----------|
| KD1 | Intrabar path: Nautilus adaptive OHLC ordering vs. vectorbt's stop-before-target convention when both are hit in one bar | Exclude trades flagged ambiguous from exact matching. Assert that the counts of ambiguous trades agree. |
| KD2 | Trailing stop update timing (Nautilus updates the trailing stop on each synthetic tick, vectorbt on bar high/low) | Wider equity tolerance. Exits within ±1 bar. |
| KD3 | Slippage application (Nautilus synthetic book vs. vectorbt multiplicative slippage) | Compare fill prices within 1e-6. Document the rounding to tick size. |
| KD4 | Whole-share rounding and cash rejections | Both configured with `round_lot=1` and the same cash buffer. Differences > 1 share fail the test. |
| KD5 | CAGR convention (calendar days vs. trading periods) | Compare via our canonical function. Report both. |

**Policy:** a cross-validation failure blocks merging. Adding a new known difference requires an entry with a justification and a review by a second person.

### 12.5 Golden regression results

- For each preset × fixture: store `golden/<preset>/<fixture>.json` (headline metrics, rounded to 1e-8) and `trades.csv` in the same format as production results (§7.5). Diffs are readable in a PR.
- CI runs all goldens. Any change fails with a readable diff (syrupy).
- **Updating goldens** requires `pytest --update-goldens`, a changelog entry, and a reason (for example, a deliberate engine upgrade). PRs that touch goldens are labeled `golden-change` and require a re-run of cross-validation.
- **Engine upgrade protocol:** bump the NautilusTrader version on a branch → run goldens and cross-validation → triage every diff as a bug (theirs or ours) or an intended behavior change → document it in `ENGINE_UPGRADES.md`.

### 12.6 Metric cross-checks

For each golden run: compare empyrical-reloaded vs. quantstats vs. Nautilus for every metric that two or more libraries provide (tolerance 1e-6 relative, or a documented convention difference). Custom metrics (§11, source **C**) have unit tests against hand-computed values and, where available, against quantstats.

---

## 13. Security and extensibility

Because Stratify is now a multi-user service from the first beta, the "later public exposure" controls move into the MVP.

| Area | Design |
|------|--------|
| **User expressions** | The formula language is parsed by a **Lark grammar** into a typed AST of whitelisted nodes and evaluated by our NumPy interpreter. There is **no `eval`, no `exec`, no attribute access, and no imports**. Resource limits: AST depth ≤ 32, nodes ≤ 500, rolling windows ≤ 10,000, and series count per spec ≤ 200, which prevents denial-of-service through expensive specs. |
| **Custom Python plugins** | **Not available in the hosted app.** Running user code on our servers requires a real sandbox: WebAssembly (Pyodide in Wasmtime), or gVisor/Firecracker per job with no network and CPU and memory limits. That is a Phase 4+ decision. Python-level sandboxes (RestrictedPython and similar) are **rejected** as insufficient. The plugin interface with causality admission tests (§4.12, §12.3) first ships in the desktop app, where users run their own code on their own machine. |
| **Tenant isolation** | Every repository method takes a `RequestContext` and filters by `owner_id`. There is no "get by ID" method without an owner. Object store keys are prefixed with `owner_id`, and downloads go through the API (or short-lived presigned URLs on S3), never through public URLs. The automated IDOR test (§12.1) covers every route. Postgres row-level security is a defense-in-depth option for Phase 4. |
| **Authentication** | OIDC sign-in, server-side sessions, CSRF tokens, and API keys stored as hashes (§9.6). The login endpoint is rate-limited. Logins, key creation and revocation, invite changes, and exports are written to `audit_log`. |
| **Secrets** | Provider API keys, OIDC client secrets, and the database password come from environment variables provided by the host's secret store (Docker secrets in the beta). They are never written to the database or logs. A log redaction filter catches `sk_` patterns and `Authorization` headers. Bring-your-own-key provider keys, when they arrive, are encrypted at rest with a per-deployment key (libsodium sealed boxes via PyNaCl, Apache-2.0). |
| **Compute abuse** | Quotas (§3.4) are enforced at the API and again in workers. There are per-job timeouts and memory limits (container `mem_limit`, plus a pre-run estimate of data size that rejects oversized runs), and caps on symbols per batch and on optimization trials. |
| **Input limits** | Request body ≤ 1 MB. CSV uploads ≤ 50 MB, parsed by Polars with a strict schema and no formula execution. Dates are validated. |
| **Exported files** | **CSV/Excel formula injection** is prevented. In CSV, text cells starting with `=`, `+`, `-`, `@`, tab, or carriage return are prefixed with `'`. This applies only to text columns, so negative numbers are unaffected. Excel uses `strings_to_formulas=False` (§11.5). In PDF, user text reaches Typst only as JSON data. |
| **Web security** | HTTPS with HSTS. A strict Content-Security-Policy (`script-src 'self'`, with no inline scripts in the SPA). Same-origin CORS. `X-Content-Type-Options`, `Referrer-Policy`, and `frame-ancestors 'none'`. Dependencies are scanned (`pip-audit`, `pnpm audit`) in CI. Container images are rebuilt weekly. |
| **Dependencies** | Lockfile with hashes (`uv lock`). The license gate and audits run in CI. Renovate keeps dependencies current, with the engine version pinned. |
| **Extensibility points** | `DataProvider` (entry point `stratify.providers`), indicators (`stratify.indicators`; plugins in desktop only), `EngineBackend` (`stratify.backends`), report sections (`stratify.report_sections`), metrics (`stratify.metrics`, which must declare a cross-check or be marked custom), and report templates (Typst and XlsxWriter builders are versioned components). |

---

## 14. Packaging, deployment, observability

### 14.1 Local development

```bash
git clone https://github.com/<org>/stratify-backtester && cd stratify-backtester
docker compose -f deploy/docker-compose.yml up -d postgres   # same Postgres as production
uv sync --all-groups                                          # python deps incl. dev (vectorbt/hypothesis test-only)
uv run stratify dev            # API with reload on :8765 + one worker + Vite dev server on :5173 (proxied); auth uses a dev login
uv run pytest -n auto          # all tests (testcontainers starts its own Postgres); `-m "not slow"` for the quick loop
docker compose -f deploy/docker-compose.yml up --build       # full stack exactly as deployed (caddy, api, worker, postgres)
```

Pre-commit hooks: `ruff` (lint and format), `mypy --strict` on `stratify.spec`, `stratify.compiler`, and `stratify.engine`, `import-linter` contracts (core imports no web, queue, or storage code; nothing outside `engine/nautilus` imports `nautilus_trader`; nothing in `src` imports test-only engines), and the license gate.

### 14.2 Deployment (hosted beta)

| Item | Choice |
|------|--------|
| Host | One Linux VM (about 8 vCPU / 32 GB / 200 GB SSD) from any provider. Docker Compose with `caddy`, `api`, `worker` (scaled with `--scale worker=N`), and `postgres` (or managed Postgres if the provider offers it cheaply). |
| Image | A single multi-stage Docker image (`python:3.12-slim` base). The SPA is built in a Node stage and copied in as static files. The same image runs `stratify serve` (api) or `stratify worker` (worker). Typst fonts and TA-Lib come from wheels, so no system packages are needed beyond `libpq`. |
| CI/CD | GitHub Actions: lint → tests (unit, property, causality, crossval, golden, api) → build the image → push to GHCR → deploy to **staging** automatically on `main` → promote to **production** with a manual approval. Deploys are `docker compose pull && up -d` over SSH, with migrations (`alembic upgrade head`) run as a one-off container first. Migrations must be backward-compatible for one release (expand, then contract). |
| Zero-downtime | Caddy routes to the new api container once its health check passes. Workers stop gracefully: they finish the current job or let it be aborted and retried, as Procrastinate supports. |
| Environments | `dev` (local), `staging` (a small VM with seeded fixture data, used for E2E tests), and `prod` (beta). |
| Backups | Nightly `pg_dump` plus a sync of the artifact volume to off-site object storage, kept for 14 days. A restore drill happens before external testers join. |

### 14.3 Later distribution

| Audience | Method | Phase |
|----------|--------|-------|
| Agents and developers | Published Python SDK (`pip install stratify-client`) and `stratify-mcp`, both pointing at the hosted API | 2 |
| Public SaaS | The same image on more VMs or a managed container platform, with S3 artifacts and managed Postgres | 4 |
| Self-hosters (optional) | The same Docker Compose bundle with docs | 4+ |
| Desktop app | PyInstaller **one-folder** bundle + pywebview, using SQLite, an in-process queue, and a local data cache (offline-capable). Signed macOS `.dmg`, Windows `.msi`, Linux AppImage. LGPL compliance as in §5.3. | 5 |

### 14.4 Configuration

Pydantic Settings, read from environment variables (`STRATIFY_*`) with a `.env` file for development. Key settings: `DATABASE_URL`, `ARTIFACT_STORE` (`local:/data/artifacts` or `s3://bucket`), OIDC client IDs, `DATA_PROVIDERS` and their keys, quota defaults, `SENTRY_DSN`.

### 14.5 Observability

- **Logging:** `structlog` JSON lines to stdout (collected by Docker), with `request_id`, `job_id`, `run_id`, and `user_id`. NautilusTrader's own logs go to a per-run log file in the artifact store, linked from the run's Assumptions tab.
- **Errors:** Sentry SDK (MIT) in api and workers, with PII scrubbing (no spec contents or emails in events).
- **Metrics:** a Prometheus `/metrics` endpoint (internal network only): request latency, job queue depth and wait time per queue, job durations, trials per second, failures by error code, cache hit rate, and disk usage. A simple Grafana dashboard, or the hosting provider's equivalent, with alerts on queue wait > 5 minutes, worker down, disk > 80%, and error-rate spikes.
- **Product analytics (beta):** first-party, in Postgres (journey funnel: sign-in → preset clone → first run → report viewed → export). No third-party trackers.
- **Diagnostics:** every problem+json error carries `request_id`. Admins can open a job's full log from the Admin screen.

---

## 15. Phased roadmap

Effort is in **engineer-weeks (ew)** for one experienced Python engineer with frontend skills, with roughly ±30% uncertainty. Hosting first moves authentication, deployment, and quotas into the MVP, and moves the desktop work to the end.

| Phase | Scope | Exit criteria | Effort |
|-------|-------|---------------|--------|
| **0. Spikes + skeleton** | (a) NautilusTrader v2 RC vs. 1.231: pick the version, build a minimal bar backtest with `ts_init` at close. (b) **Validate the `next_open` mechanism**; if it fails, fall back to `on_close`. (c) Custom bps fill model. (d) SMA crossover parity with vectorbt. (e) Measure trials/sec with `reset()`. (f) Deployment skeleton: Docker image, Compose (caddy, api, worker, postgres), CI/CD to staging, OIDC login, Procrastinate hello-world job with abort. (g) A hello-world Typst PDF and XlsxWriter workbook from fixture CSVs. | Spike report and ADRs in `docs/adr/`. Staging is reachable over HTTPS with login. | **2.5 ew** |
| **1. MVP: hosted closed beta** | Spec v1 (models, JSON Schema, validator, formula parser); about 25 catalog indicators; compiler (single timeframe); NautilusBackend (long and short, %-stop/TP/trailing, sizing, commission and slippage); yfinance and user CSV upload; Parquet bar cache with snapshots; **CSV results** (§7.5); Postgres schema with Alembic; Procrastinate jobs with progress, abort, timeouts, and quotas; metrics; API (strategies, versions, validate, backtests sync/async, runs, report JSON, CSV downloads, catalog, presets, keys); Python SDK; **Excel export** (Summary + Trade Log + Monthly + Metrics + Assumptions); **GUI**: sign-in, Preset Gallery (5 presets with tutorials), Strategy Builder (visual, JSON, preview), Run drawer, Report (Overview, Trades, Returns, Assumptions, Export menu), History. Admin invites. Backups. Causality suite, cross-validation for 4 presets, goldens, IDOR tests, license gate. | The internal team completes journeys J1, J2 (single timeframe), J4, J5, and J6 (Excel and CSV) on the hosted beta with no help, and CI is green. An agent can complete a backtest through the API in under 10 calls. | **13–15 ew** |
| **2. Optimization + MTF + batches + PDF** | Optuna (grid, random, TPE) on RDBStorage; objectives and constraints; holdout and walk-forward; stability; DSR; overfit badge; results views; promote; optimization Excel export. Multi-timeframe (`align.py` + MTF leakage suite + preset). Universe batches. Formula editor. About 60 indicators. **Typst PDF reports.** HTML export. MCP server. Rolling metrics, drawdown table, per-symbol breakdown. **Licensed data vendor integrated** (gate for external testers, §7.7). | J3 works end to end with resume. MTF cross-validation passes. A licensed provider is live. External beta testers are invited. | **10–12 ew** |
| **3. Portfolio + comparison + advanced analytics** | Portfolio mode (shared cash, ranking, rebalancing) + Dual-Momentum preset + bt cross-validation. Compare view, with Excel and PDF comparison exports. Monte Carlo, cost sensitivity, regime analysis. NSGA-II, PBO. Margin and shorting details. Crypto via CCXT. Export to a standalone NautilusTrader script. | Portfolio goldens pass. Positive feedback from external beta testers on the core journeys. | **9–11 ew** |
| **4. Public SaaS launch** | Billing (Stripe) and plans through `Entitlements`. Public sign-up. S3 artifacts, managed Postgres, horizontal workers. Security review and penetration test. Legal review (terms of service, privacy, data vendor terms). Docs site (cookbook, API guide, agent guide). Status page. Support tooling. | Launch readiness checklist signed off. | **8–10 ew** |
| **5. Desktop app** | SQLite repositories, in-process job queue, local artifact store, offline data cache, bring-your-own-key providers, local plugins with admission tests, PyInstaller + pywebview installers with signing, auto-update, LGPL bundling compliance. | Offline journeys J1–J6 work on macOS, Windows, and Linux. | **8–10 ew** |

Total to the public SaaS launch (Phases 0–4): about **43–51 engineer-weeks**. The desktop app adds 8–10.

### 15.1 Future additions (not scheduled)

- **AI strategy assistant (chatbot).** A chat panel that helps users **define strategies** (turn "buy when the 50-day crosses above the 200-day, but only if volume is above average" into a validated spec, shown as a diff the user accepts) and **explain results** (why the drawdown happened, what the overfit badge means, how the costs affected returns). It is grounded in the run's report JSON, assumptions, and warnings. **This is not being worked on now.** The design keeps the door open: it would be built on the existing API and MCP tools, with no changes to the core (see the seams in §3.5). Open questions for when it is picked up: model provider and cost per user, an evaluation suite (spec correctness, faithfulness of explanations), guardrails against advice-like answers, and what user data is sent to the model provider.

---

## 16. Risks, open questions, assumptions

### 16.1 Risks

| ID | Risk | Likelihood / impact | Mitigation |
|----|------|---------------------|------------|
| R1 | **NautilusTrader API churn** (v2.0 imminent, frequent breaking releases; the 2.0 migration is a real port and needs Python 3.13, §5.11) | High / Medium | Exact pin. Single adapter package (import-linter). Goldens and cross-validation gate upgrades. Upgrade protocol (§12.5). |
| R2 | **LGPL interpretation**, which now matters only for the desktop app (Phase 5). Hosted use has no source obligations. | Low now / Medium later | One-folder bundle, unmodified library, notices, legal review before the desktop release. Fallback: Zipline-reloaded backend. |
| R3 | **`next_open` fills are not native to NautilusTrader** | Medium / Medium | Phase 0 spike. Fallback: `on_close` default with a mandatory minimum slippage, clearly labeled. |
| R4 | **Market data licensing**, which hosting makes urgent: we display Yahoo data to others | **High / High** | yfinance for the internal team only. A licensed vendor integrated in Phase 2 is a **hard gate** before external testers. Provider policy enforcement by invite cohort (§7.7). |
| R5 | **yfinance breakage** (unofficial API, and server IPs may be rate-limited or blocked more than home IPs) | High / Medium | Shared cache, nightly sync with backoff, user CSV upload, and an early move to a licensed vendor. |
| R6 | **Dividends under `split_only` are ignored** | Certain / Low–Medium | `total_return` is the default. The report shows the missed dividend yield. |
| R7 | **Multi-timeframe alignment is custom glue** in the execution path | Medium / High | Leakage suite, engine-native verification mode, MTF cross-validation. |
| R8 | **Short borrow costs and availability** are not modeled | Certain / Medium | Flat bps cost, documented. Warning on short-heavy strategies. |
| R9 | **Optimization compute cost** on shared servers | Medium / Medium | Quotas and daily compute budgets, TPE by default, per-queue workers, and the ability to scale worker VMs. |
| R10 | **Survivorship bias** in universe runs | Certain / Medium | Warning badge. Licensed provider with delisted data. |
| R11 | **pandas-ta-classic / quantstats maintenance** | Medium / Low | Non-core use only, pinned, causality-tested. |
| R12 | **Users over-trust results** | Medium / High | Assumptions are always visible (including on Excel and PDF), overfit badges, disclaimers. |
| R13 | **vectorbt as a test oracle** | Low / Low | Dev-only. Fallback oracle: backtesting.py (test-only). |
| R14 | **Operating a multi-user service** (security incident, data loss, downtime) | Medium / High | §13 controls from day one, backups with a restore drill, staging environment, Sentry and alerts, small invite-only cohort. |
| R15 | **CSV loses type information** (results misread as text, timezone confusion, float precision) | Medium / Low | Declared schema in `manifest.json` (no type inference), shortest round-trip floats, UTC `Z` timestamps, and the round-trip property test (§12.1). |
| R16 | **Typst binding churn** (typst-py is pre-1.0 and pins a Typst version; template syntax changes between Typst releases) | Medium / Low | Pin the binding. Version the template. Run PDF compile tests on every preset. Excel and HTML remain available if PDF breaks. |

### 16.2 Open questions (need your input)

1. **Beta cohort (Q1):** internal team only until the licensed vendor lands in Phase 2? This decides whether yfinance can remain acceptable for the beta.
2. **Data vendor and budget:** which vendor (Tiingo, Massive, Alpaca, other), and what monthly budget? Terms for "display to our users" vary widely in price.
3. **Hosting provider preference** (any VM provider works; managed Postgres is optional) and the beta domain name.
4. **Rename the package** from `backtest_lab` to `stratify` and the GitHub repo to `stratify-backtester` (recommended before Phase 1).

### 16.3 Assumptions

- Assumptions Q2–Q5 from §0.
- **Hosted closed beta first**, with about 5–30 users, a single VM, and invite-only access. The desktop app comes in Phase 5.
- Data volume ≤ about 5,000 symbol-timeframe series in the shared cache. Results are CSV, typically < 5 MB per daily run.
- Daily bars are the main use case. Intraday depth depends on the provider.
- Default execution: `next_open` fills (pending R3), 5 bps slippage, $0.005/share commission with a $1 minimum, `total_return` adjustment.

### 16.4 Disclaimer

Stratify is software for research and education. **Nothing it produces is investment, financial, legal, or tax advice.** Backtests are hypothetical: they rely on historical data that may be inaccurate, incomplete, or adjusted, and on simplified execution assumptions (§5.5), and they suffer from biases such as survivorship and data snooping. Past performance, simulated or real, does not guarantee future results. This disclaimer appears in the GUI footer, on the Summary sheet of every Excel report, on the last page of every PDF, in each CSV bundle's `README.txt`, and in API responses (`/v1/version` → `disclaimer`).

---

## Appendix A: Sources

All checked **2026-11-01** (GitHub REST API repository metadata, latest release, and LICENSE files; PyPI JSON API; official documentation).

**Engines**
- NautilusTrader: [github.com/nautechsystems/nautilus_trader](https://github.com/nautechsystems/nautilus_trader) (LGPL-3.0; v1.231.0 2026-08-02; v2.0.0rc8 on PyPI 2026-10-29; Python `>=3.12,<3.15`) · [PyPI](https://pypi.org/project/nautilus_trader/) · Docs: [Backtesting](https://nautilustrader.io/docs/latest/concepts/backtesting), and in-repo docs used for bar timestamps, `on_bar` timing, and the next-bar-open gap: [docs/concepts/backtesting/bar-execution.md](https://github.com/nautechsystems/nautilus_trader/blob/develop/docs/concepts/backtesting/bar-execution.md), [fill-models.md](https://github.com/nautechsystems/nautilus_trader/blob/develop/docs/concepts/backtesting/fill-models.md), [fill-prices-and-matching.md](https://github.com/nautechsystems/nautilus_trader/blob/develop/docs/concepts/backtesting/fill-prices-and-matching.md), [apis-and-runs.md](https://github.com/nautechsystems/nautilus_trader/blob/develop/docs/concepts/backtesting/apis-and-runs.md) (`reset()` for repeated runs), [portfolio.md](https://github.com/nautechsystems/nautilus_trader/blob/develop/docs/concepts/portfolio.md) (statistics), [orders](https://github.com/nautechsystems/nautilus_trader/tree/develop/docs/concepts/orders) (trailing stop and bracket order types), [statistics crate](https://github.com/nautechsystems/nautilus_trader/tree/develop/crates/analysis/src/statistics)
- vectorbt: [github.com/polakowo/vectorbt](https://github.com/polakowo/vectorbt) · [LICENSE.md (Apache-2.0 + Commons Clause)](https://github.com/polakowo/vectorbt/blob/master/LICENSE.md) · [PyPI v1.2.0, 2026-10-19](https://pypi.org/project/vectorbt/) · [python.financial review noting the "source-available" status](https://python.financial/tools/vectorbt/)
- Zipline-reloaded: [github.com/stefan-jansen/zipline-reloaded](https://github.com/stefan-jansen/zipline-reloaded) (Apache-2.0, 3.2.1 2026-10-25)
- bt: [github.com/pmorissette/bt](https://github.com/pmorissette/bt) (MIT, v1.4.1 2026-10-10)
- backtesting.py: [github.com/kernc/backtesting.py](https://github.com/kernc/backtesting.py) (AGPL-3.0, PyPI 0.6.6 2026-07-22)
- Backtrader: [github.com/mementum/backtrader](https://github.com/mementum/backtrader) (GPL-3.0; last push 2024-08-19; PyPI 1.9.78.123 2023-04-19)
- QuantConnect LEAN: [github.com/QuantConnect/Lean](https://github.com/QuantConnect/Lean) (Apache-2.0)
- Lumibot: [github.com/Lumiwealth/lumibot](https://github.com/Lumiwealth/lumibot) (GPL-3.0)
- Qlib: [github.com/microsoft/qlib](https://github.com/microsoft/qlib) (MIT, v0.9.8 2026-10-08)
- hftbacktest: [github.com/nkaz001/hftbacktest](https://github.com/nkaz001/hftbacktest) (MIT)
- Survey of newer projects: [DEV Community: "What the 2026 Python Backtesting Lists Are Missing"](https://dev.to/abed_builds/what-the-2026-python-backtesting-lists-are-missing-432c), [Viprasol-Tech/backtesting-python](https://github.com/Viprasol-Tech/backtesting-python), [GitHub topic: backtesting](https://github.com/topics/backtesting)

**Indicators, metrics, optimization**
- TA-Lib Python: [github.com/TA-Lib/ta-lib-python](https://github.com/TA-Lib/ta-lib-python) (BSD-2, 0.8.3 2026-10-28, binary wheels on [PyPI](https://pypi.org/project/TA-Lib/)) · C library [github.com/TA-Lib/ta-lib](https://github.com/TA-Lib/ta-lib) (BSD-3)
- pandas-ta: [PyPI](https://pypi.org/project/pandas-ta/) (last release 0.4.71b0, 2025-09-14); `github.com/twopirllc/pandas-ta` returns 404 on 2026-11-01; archival notice quoted at [pandas-ta-classic on PyPI](https://pypi.org/project/pandas-ta-classic/) · [ecosyste.ms entry](https://repos.ecosyste.ms/hosts/GitHub/repositories/twopirllc%2Fpandas-ta)
- pandas-ta-classic: [github.com/xgboosted/pandas-ta-classic](https://github.com/xgboosted/pandas-ta-classic) (MIT, 0.9.0 2026-10-28)
- ta: [github.com/bukosabino/ta](https://github.com/bukosabino/ta) (MIT, 0.11.0 2023-11-02)
- empyrical-reloaded: [github.com/stefan-jansen/empyrical-reloaded](https://github.com/stefan-jansen/empyrical-reloaded) (Apache-2.0, 0.7.1 2026-10-26) · original [quantopian/empyrical](https://github.com/quantopian/empyrical) (last release 2020)
- pyfolio-reloaded: [github.com/stefan-jansen/pyfolio-reloaded](https://github.com/stefan-jansen/pyfolio-reloaded) (Apache-2.0, 0.10.1 2026-10-25)
- quantstats: [github.com/ranaroussi/quantstats](https://github.com/ranaroussi/quantstats) (Apache-2.0, 0.0.86 2026-09-27)
- Optuna: [github.com/optuna/optuna](https://github.com/optuna/optuna) (MIT, v5.0.0 2026-09-07)
- scikit-optimize: [PyPI](https://pypi.org/project/scikit-optimize/) (0.10.2, 2024-06-04) · Nevergrad: [PyPI](https://pypi.org/project/nevergrad/) (1.0.12, 2025-04-23)

**Data**
- yfinance: [github.com/ranaroussi/yfinance](https://github.com/ranaroussi/yfinance) (Apache-2.0, 1.7.0 2026-08-26; README: "the Yahoo! finance API is intended for personal use only")
- Massive (formerly Polygon.io): [rebrand notice, Nov 2025](https://rcnamericageorgia.blogspot.com/2025/11/polygonio-is-now-massive.html) · [massive.com](https://massive.com/blog/tag/announcement)
- alpaca-py (Apache-2.0), tiingo (MIT), exchange_calendars (Apache-2.0), pandas_market_calendars (MIT): PyPI metadata checked 2026-11-01

**Platform and UI**
- FastAPI (MIT), Pydantic (MIT), SQLAlchemy (MIT), Alembic (MIT), DuckDB (MIT), PyArrow (Apache-2.0), Polars (MIT), Numba (BSD), Plotly (MIT), WeasyPrint (BSD), `mcp` SDK (MIT), Hypothesis (MPL-2.0): PyPI metadata checked 2026-11-01
- [tradingview/lightweight-charts](https://github.com/tradingview/lightweight-charts) (Apache-2.0; its NOTICE requires TradingView attribution in the UI) · [react-querybuilder](https://github.com/react-querybuilder/react-querybuilder) (MIT) · [plotly.js](https://github.com/plotly/plotly.js) (MIT) · [pywebview](https://github.com/r0x0r/pywebview) (BSD-3) · [PyInstaller](https://github.com/pyinstaller/pyinstaller) (GPL-2.0 with bootloader exception) · [modelcontextprotocol/python-sdk](https://github.com/modelcontextprotocol/python-sdk) (MIT)

**Hosting, queue, and reports (added in v1.1, checked 2026-11-01)**
- Typst: [github.com/typst/typst](https://github.com/typst/typst) (Apache-2.0) · Python binding [messense/typst-py](https://github.com/messense/typst-py) (Apache-2.0; [PyPI `typst` 0.15.0, 2026-06-16](https://pypi.org/project/typst/))
- XlsxWriter: [github.com/jmcnamara/XlsxWriter](https://github.com/jmcnamara/XlsxWriter) (BSD-2-Clause, 3.3.1 2026-10-28) · openpyxl (MIT, 3.1.5, test-only)
- matplotlib (PSF-based license, 3.11.2 2026-09-11) · Kaleido 1.x requires a separate Chrome install: [PyPI kaleido](https://pypi.org/project/kaleido/)
- Procrastinate: [github.com/procrastinate-org/procrastinate](https://github.com/procrastinate-org/procrastinate) (MIT, 3.10.0 2026-09-23) · [cancellation and abort docs](https://github.com/procrastinate-org/procrastinate/blob/main/docs/howto/advanced/cancellation.md) · psycopg 3 (LGPL-3.0, 3.3.6)
- Rejected queues: RQ (BSD-2, 3.0.0), Celery (BSD-3, 5.6.3), arq (MIT, 0.28.0, 2026-04-16)
- Authlib (BSD-3, 1.9.1) · sentry-sdk (MIT, 2.73.0) · boto3 (Apache-2.0) · Caddy (Apache-2.0)

**Methodology**
- Bailey, D. H. & López de Prado, M. (2014). *The Deflated Sharpe Ratio: Correcting for Selection Bias, Backtest Overfitting and Non-Normality.* Journal of Portfolio Management 40(5).
- Bailey, D. H., Borwein, J., López de Prado, M. & Zhu, Q. J. (2017). *The Probability of Backtest Overfitting.* Journal of Computational Finance 20(4).

## Appendix B: Repository layout

```
stratify-backtester/
├── pyproject.toml                  # uv; package "stratify"; groups: dev (vectorbt, bt, hypothesis, pytest...), docs
├── src/stratify/
│   ├── spec/                       # Pydantic models, JSON Schema export, validator, migrations, canonicalize
│   │   └── formula/                # Lark grammar + AST
│   ├── catalog/                    # indicators (manifest + TA-Lib/pandas-ta-classic bindings), operators, metrics, timeframes
│   ├── presets/<id>/               # spec.json, tutorial.md, defaults.runconfig.json, golden/
│   ├── compiler/                   # resolve, indicators, formula eval, align (MTF), signal plan
│   ├── engine/
│   │   ├── base.py                 # EngineBackend protocol, EngineResult
│   │   └── nautilus/               # ONLY place importing nautilus_trader: backend, strategy, fill_model, fees, data, results
│   ├── optimize/                   # optuna orchestration, walk-forward, robustness, overfit assessment
│   ├── metrics/                    # library wrappers + custom.py (isolated)
│   ├── reports/                    # report model; csv_bundle.py, xlsx.py (XlsxWriter), pdf.py (Typst), html.py
│   │   └── templates/              # report.typ, fonts/ (OFL), report.html.j2
│   ├── data/                       # providers/, ingest, resample, adjust, calendar, cache, snapshots
│   ├── jobs/                       # JobQueue interface + Procrastinate implementation, progress, cancellation, quotas
│   ├── store/                      # SQLAlchemy models, repositories, alembic/, ArtifactStore (local FS | S3)
│   ├── auth/                       # OIDC login (Authlib), sessions, API keys, invites, entitlements
│   ├── api/                        # FastAPI app, routers, auth, errors, idempotency
│   ├── client/                     # Python SDK
│   ├── mcp/                        # MCP server
│   ├── cli.py                      # `stratify serve | worker | dev | run | data sync | admin invite ...`
│   └── settings.py
├── web/                            # React + TS SPA (Vite); built into src/stratify/api/static at release
├── deploy/                         # docker-compose.yml (dev + beta), Dockerfile, Caddyfile, backup scripts
├── tests/{unit,property,causality,crossval,golden,api,e2e,fixtures}/
├── docs/{DESIGN.md, adr/, api-guide.md, agent-guide.md, strategy-cookbook.md}
└── licenses/{ALLOWLIST.md, THIRD_PARTY_LICENSES}
```

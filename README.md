# backtest-lab (Stratify, working name)

A strategy backtesting app: design trading strategies visually or as JSON, backtest them on real market data, and read the results. It is a translation and orchestration layer on top of [NautilusTrader](https://github.com/nautechsystems/nautilus_trader), which does all the simulation. See [docs/DESIGN.md](docs/DESIGN.md) for the full design.

> Research tool only. Backtested results are hypothetical and are not financial advice. Market data comes from Yahoo Finance via yfinance, which is for personal use only.

## Status: first working version (local testing)

Included:

- **Six starter strategies** with tutorials: Buy & Hold, SMA Crossover, RSI Mean Reversion, Bollinger Breakout, MACD Trend (long/short), Donchian Breakout.
- **Strategy builder**: parameters (link any number to a tunable parameter with `{x}`), indicators (24 TA-Lib indicators), ALL/ANY/NOT condition trees with comparisons, crossovers and rising/falling tests, stop loss / take profit / trailing stop, position sizing, a JSON tab, live validation with located errors, immutable versions, and a signal preview chart.
- **Symbol search**: fuzzy search on ticker or company name over about 15,000 US and NSE (India) securities, built from the exchanges' official symbol files, with Yahoo search as an online fallback (e.g. BSE `.BO`). Shows exchange, type, currency, sector, market cap and session times.
- **Indian stocks** run in INR with NSE/BSE session times (09:15–15:30 Kolkata); US stocks run in USD.
- **Backtests** of one symbol on daily bars through NautilusTrader, run in background worker processes with live progress and cancellation. The report shows KPIs vs buy & hold, equity, drawdown, trades on the price chart, trade log, all metrics and assumptions. Results are stored as CSV, with an **Excel report** (summary, filterable trade log, monthly returns, metrics, equity, assumptions) and a history page.
- **Parameter optimization** (Optuna): grid, random or Bayesian (TPE) search over any strategy's parameters, maximizing Sharpe, Sortino, Calmar, CAGR, total return, profit factor or drawdown, with metric constraints. Validation can be none, a holdout, or walk-forward (anchored or rolling). Overfitting diagnostics:
  - out-of-sample vs in-sample Sharpe;
  - the Deflated Sharpe Ratio;
  - neighbourhood stability of the best parameters;
  - walk-forward efficiency;
  - an overfit badge that explains each rule it fired.

  Results show a ranked trial table, a parameter heatmap, walk-forward folds and the out-of-sample equity curve, and any parameter set can be saved as a new strategy version and backtested. Every trial is an ordinary backtest through the same engine path.
- **REST API** under `/api/v1` (OpenAPI docs at `/docs`).

Not yet included (deliberately): authentication, MCP server, multi-timeframe and multi-symbol runs, PDF export. See the roadmap in the design doc.

## Run it

Requirements: [uv](https://docs.astral.sh/uv/) and Node.js with pnpm (only to build the GUI).

```bash
uv sync                                   # Python deps (Python 3.12 is installed by uv if needed)
cd web && pnpm install && pnpm build && cd ..   # builds the GUI into src/backtest_lab/api/static
uv run backtest-lab serve --open          # http://127.0.0.1:8765
```

Data, the SQLite database and results CSVs go to `./.data` (override with `BACKTEST_LAB_DATA_DIR`). The first backtest of a symbol downloads its full daily history; later runs use the local Parquet cache, which refreshes every 12 hours.

For frontend development, run `uv run backtest-lab serve` and `cd web && pnpm dev` (Vite on :5173 proxies `/api` to :8765).

## Tests

```bash
uv run pytest -q
```

The suite runs without network access (synthetic data). It covers:

- spec validation;
- look-ahead tests: truncating future data never changes past indicator values or signals, for every indicator and preset;
- engine scenarios with hand-computed fills: next-open timing, slippage, stops intrabar and on gaps, take profit, trailing stop, reversals, cost-aware sizing, accounting reconciliation;
- **cross-validation against vectorbt**, an independent engine (`tests/crossval`, with documented known differences);
- **golden regression results** for every preset (`tests/golden`; regenerate deliberately with `--update-goldens`);
- the optimizer:
  - walk-forward windows never overlap or leak;
  - a trial reproduces a normal backtest exactly;
  - constraints, TPE and walk-forward behave as specified;
  - the Deflated Sharpe Ratio reproduces Bailey & López de Prado's worked example;
  - optimizing pure noise is never called robust;
- the background job manager (real worker processes, cancellation), the symbol directory and search, the Excel export, and the API end to end.

## Execution model (this version)

- Rules are evaluated at each daily bar's close, using only that bar and earlier data.
- **Default fills: next bar's open.** An opening quote is injected at each session open, and orders decided at the previous close execute on it. "Same bar's close" fills are available as an optimistic alternative.
- **Slippage and spread** (default 5 bps, 0 bps) apply to every market order through a custom NautilusTrader fill model; commission is a percentage of traded value.
- Stops, targets and trailing stops are native NautilusTrader orders, placed after the entry fills and anchored to the fill price. Intrabar moves through a stop fill at the stop price; gaps fill at the open. No extra slippage applies to them, which is slightly optimistic.
- Percent-of-equity sizing in whole shares; entries only when flat. Shorts use a 1x margin account with no borrow costs.
- Prices are Yahoo's split- and dividend-adjusted series. Daily bars are timestamped at the session close: 16:00 New York for US listings, 15:30 Kolkata for NSE/BSE, and 00:00 UTC of the next day for other markets, which is conservative.

## Development notes

- `uv run backtest-lab serve` holds uv's environment lock while the server runs, which blocks `uv add` / `uv sync`. For a long-running dev server, use `.venv/bin/backtest-lab serve` instead.
- The symbol directory (`.data/symbols.db`) builds in the background on first start (about a minute) and refreshes weekly. Search falls back to Yahoo meanwhile.

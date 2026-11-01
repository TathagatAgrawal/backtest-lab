"""FastAPI application: REST API under /api/v1 plus the built web GUI at /.

No authentication in this first working version (local testing only); the
server binds to 127.0.0.1 by default. Errors follow RFC 9457 problem+json with
an ``errors`` list of ``{loc, code, message, hint}`` (docs/DESIGN.md §9.4).
"""

from __future__ import annotations

import copy
import datetime as dt
import logging
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pandas as pd
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, ValidationError

from backtest_lab import __version__
from backtest_lab.catalog import OPERATORS, catalog_json
from backtest_lab.compiler.compile import compile_plan
from backtest_lab.data.bars import DataError, load_bars
from backtest_lab.metrics import METRIC_INFO
from backtest_lab.optimize.models import (
    CONSTRAINT_METRICS,
    MAX_GRID,
    OBJECTIVES,
    OptimizationConfig,
    SpaceError,
    grid_size,
    search_space,
)
from backtest_lab.jobs import JobManager
from backtest_lab.presets import list_presets, load_preset
from backtest_lab.reports.xlsx import build_workbook
from backtest_lab.settings import data_dir
from backtest_lab.spec.models import PRICE_FIELDS, RunConfig, StrategySpec
from backtest_lab.spec.validate import SpecError, SpecValidationError, validate_spec, warmup_bars
from backtest_lab.store.db import Store, new_id
from backtest_lab.symbols.directory import get_directory
from backtest_lab.symbols.info import search_symbols, symbol_info

log = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "static"
DISCLAIMER = "Research tool only. Backtested results are hypothetical and not financial advice."


class ApiError(Exception):
    """An error rendered as problem+json."""

    def __init__(self, status: int, code: str, title: str, errors: list[dict] | None = None, detail: str | None = None):
        """Store status, code, title and optional per-field errors."""
        super().__init__(title)
        self.status, self.code, self.title, self.errors, self.detail = status, code, title, errors or [], detail


class _Body(BaseModel):
    """Base for request bodies: unknown fields are rejected."""

    model_config = ConfigDict(extra="forbid")


class ValidateBody(_Body):
    """Body of POST /strategies:validate."""

    spec: dict
    params: dict[str, Any] | None = None


class CreateStrategyBody(_Body):
    """Body of POST /strategies: a spec or a preset to clone."""

    spec: dict | None = None
    from_preset: str | None = None


class VersionBody(_Body):
    """Body of POST /strategies/{id}/versions."""

    spec: dict
    change_note: str | None = None


class PreviewBody(_Body):
    """Body of POST /preview: compile signals only (no engine)."""

    spec: dict
    params: dict[str, Any] | None = None
    symbol: str
    start: dt.date = dt.date(2018, 1, 1)
    end: dt.date | None = None


class OptimizationBody(_Body):
    """Body of POST /optimizations: a saved strategy (latest or given version) or an inline spec."""

    strategy_id: str | None = None
    strategy_version_id: str | None = None
    spec: dict | None = None
    config: dict = {}
    run_config: dict


class PromoteBody(_Body):
    """Body of POST /optimizations/{id}/promote."""

    params: dict[str, Any]
    change_note: str | None = None
    run_backtest: bool = True


class BacktestBody(_Body):
    """Body of POST /backtests: a saved strategy (latest or given version) or an inline spec."""

    strategy_id: str | None = None
    strategy_version_id: str | None = None
    spec: dict | None = None
    params: dict[str, Any] | None = None
    run_config: dict


def _problem(err: ApiError) -> JSONResponse:
    """Render an ApiError as application/problem+json."""
    body = {"type": f"about:blank#{err.code}", "title": err.title, "status": err.status, "code": err.code,
            "detail": err.detail, "errors": err.errors}
    return JSONResponse(body, status_code=err.status, media_type="application/problem+json")


def _spec_errors(exc: SpecValidationError) -> ApiError:
    """Convert spec validation failures into a 422 ApiError."""
    n = len(exc.errors)
    return ApiError(422, "validation_error", "Strategy spec is invalid", [e.as_dict() for e in exc.errors],
                    f"{n} problem{'s' if n != 1 else ''} found.")


def _data_error(exc: DataError) -> ApiError:
    """Convert data loading failures into an ApiError."""
    status = 424 if exc.code == "data_unavailable" else 422
    return ApiError(status, exc.code, exc.message, [{"loc": ["symbol"], "code": exc.code, "message": exc.message,
                                                     "hint": exc.hint}])


def _pydantic(exc: ValidationError, prefix: str) -> ApiError:
    """Convert a Pydantic error on a sub-object into a 422 ApiError."""
    errs = [SpecError((prefix, *e["loc"]), e["type"], e["msg"]).as_dict() for e in exc.errors()]
    return ApiError(422, "validation_error", f"Invalid {prefix}", errs)


def _ts_list(index: pd.DatetimeIndex) -> list[int]:
    """Unix seconds for chart libraries."""
    return (index.asi8 // 1_000_000_000).tolist()


def _series(values: pd.Series) -> list[float | None]:
    """A float series as a JSON list with NaN -> null."""
    return [None if pd.isna(v) else round(float(v), 6) for v in values]


def create_app(root: Path | None = None, inline_runs: bool | None = None) -> FastAPI:
    """Build the FastAPI app; ``inline_runs`` runs backtests in-process (tests)."""
    if root is not None:
        os.environ["BACKTEST_LAB_DATA_DIR"] = str(root)  # worker processes read the same cache
    root = root or data_dir()
    store = Store(root)
    inline = inline_runs if inline_runs is not None else os.environ.get("BACKTEST_LAB_INLINE") == "1"
    jobs = JobManager(store, str(root), workers=max(1, min(2, (os.cpu_count() or 2) - 1)), inline=inline)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        """Recover state on startup, refresh the symbol directory, stop workers on shutdown."""
        n = store.mark_interrupted()
        if n:
            log.info("Marked %d unfinished runs as interrupted.", n)
        if not inline:
            get_directory().ensure_fresh(background=True)
        yield
        jobs.shutdown()

    app = FastAPI(title="Stratify API (backtest-lab)", version=__version__,
                  description="Strategy backtesting API. " + DISCLAIMER, lifespan=lifespan)

    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError) -> JSONResponse:
        """Render ApiErrors."""
        return _problem(exc)

    @app.exception_handler(SpecValidationError)
    async def _spec_error(_: Request, exc: SpecValidationError) -> JSONResponse:
        """Render spec validation errors."""
        return _problem(_spec_errors(exc))

    @app.exception_handler(DataError)
    async def _data_err(_: Request, exc: DataError) -> JSONResponse:
        """Render data errors."""
        return _problem(_data_error(exc))

    # Meta & catalog ----------------------------------------------------------------
    @app.get("/api/v1/health")
    def health() -> dict:
        """Liveness and versions."""
        import nautilus_trader

        return {"status": "ok", "version": __version__, "engine": f"nautilus_trader {nautilus_trader.__version__}",
                "disclaimer": DISCLAIMER}

    @app.get("/api/v1/catalog/indicators")
    def indicators() -> list[dict]:
        """Indicator catalog with inputs, parameter ranges and outputs."""
        return catalog_json()

    @app.get("/api/v1/catalog")
    def catalog() -> dict:
        """Everything the builder needs in one call."""
        return {"indicators": catalog_json(), "operators": OPERATORS, "price_fields": list(PRICE_FIELDS),
                "metrics": METRIC_INFO, "timeframes": ["1d"], "objectives": OBJECTIVES,
                "constraint_metrics": CONSTRAINT_METRICS}

    @app.get("/api/v1/schemas/strategy")
    def strategy_schema() -> dict:
        """JSON Schema of the strategy spec."""
        return StrategySpec.model_json_schema(by_alias=True)

    # Presets -----------------------------------------------------------------------
    @app.get("/api/v1/presets")
    def presets() -> list[dict]:
        """Starter strategies (without tutorials, for the gallery)."""
        return [{k: v for k, v in p.items() if k != "tutorial"} for p in list_presets()]

    @app.get("/api/v1/presets/{preset_id}")
    def preset(preset_id: str) -> dict:
        """One preset including its tutorial."""
        try:
            return load_preset(preset_id)
        except KeyError:
            raise ApiError(404, "not_found", f"No preset '{preset_id}'.") from None

    # Strategies -------------------------------------------------------------------
    @app.get("/api/v1/strategies")
    def strategies() -> list[dict]:
        """All saved strategies."""
        return store.list_strategies()

    @app.post("/api/v1/strategies", status_code=201)
    def create_strategy(body: CreateStrategyBody) -> dict:
        """Create a strategy from a spec or by cloning a preset."""
        if body.from_preset:
            try:
                spec = load_preset(body.from_preset)["spec"]
            except KeyError:
                raise ApiError(404, "not_found", f"No preset '{body.from_preset}'.") from None
            return store.create_strategy(spec, f"Cloned from preset '{body.from_preset}'")
        if body.spec is None:
            raise ApiError(422, "validation_error", "Provide 'spec' or 'from_preset'.")
        spec, _ = validate_spec(body.spec)
        return store.create_strategy(spec.model_dump(mode="json", by_alias=True, exclude_none=True))

    @app.post("/api/v1/strategies:validate")
    def validate(body: ValidateBody) -> dict:
        """Validate a spec without saving; returns derived info on success."""
        spec, values = validate_spec(body.spec, body.params)
        return {"valid": True, "params": values, "warmup_bars": warmup_bars(spec, values),
                "spec": spec.model_dump(mode="json", by_alias=True, exclude_none=True)}

    def _get_strategy(strategy_id: str) -> dict:
        """Fetch a strategy or raise 404."""
        s = store.get_strategy(strategy_id)
        if s is None:
            raise ApiError(404, "not_found", f"No strategy '{strategy_id}'.")
        return s

    @app.get("/api/v1/strategies/{strategy_id}")
    def get_strategy(strategy_id: str) -> dict:
        """A strategy with its latest version."""
        return _get_strategy(strategy_id)

    @app.delete("/api/v1/strategies/{strategy_id}", status_code=204)
    def delete_strategy(strategy_id: str) -> Response:
        """Delete a strategy (its runs remain in history)."""
        if not store.delete_strategy(strategy_id):
            raise ApiError(404, "not_found", f"No strategy '{strategy_id}'.")
        return Response(status_code=204)

    @app.get("/api/v1/strategies/{strategy_id}/versions")
    def versions(strategy_id: str) -> list[dict]:
        """Version history, newest first."""
        _get_strategy(strategy_id)
        return store.list_versions(strategy_id)

    @app.post("/api/v1/strategies/{strategy_id}/versions", status_code=201)
    def add_version(strategy_id: str, body: VersionBody) -> dict:
        """Save a new immutable version (validated first)."""
        _get_strategy(strategy_id)
        spec, _ = validate_spec(body.spec)
        ver = store.add_version(strategy_id, spec.model_dump(mode="json", by_alias=True, exclude_none=True),
                                body.change_note)
        return ver

    # Preview (compiler only) ---------------------------------------------------------
    @app.post("/api/v1/preview")
    def preview(body: PreviewBody) -> dict:
        """Compile signals on real bars for the builder chart; no simulation is run."""
        spec, values = validate_spec(body.spec, body.params)
        warm = warmup_bars(spec, values)
        bars, first = load_bars(body.symbol, body.start, body.end, warm)
        plan = compile_plan(spec, values, bars, trade_start=first)
        window = bars.index >= first
        b = bars.loc[window]
        times = _ts_list(b.index)
        sig = plan.signals.loc[window]
        return {
            "symbol": body.symbol.upper(),
            "bars": {"time": times, "open": _series(b["open"]), "high": _series(b["high"]),
                     "low": _series(b["low"]), "close": _series(b["close"]), "volume": _series(b["volume"])},
            "indicators": {k: _series(v.loc[window]) for k, v in plan.indicators.items()},
            "signals": {c: [t for t, flag in zip(times, sig[c].to_numpy()) if flag] for c in sig.columns},
            "warmup_bars": warm,
        }

    # Backtests & runs ------------------------------------------------------------------
    def _resolve_strategy(strategy_id: str | None, version_id: str | None, spec: dict | None):
        """Return (strategy, version, spec_raw) for a request naming a strategy, a version, or an inline spec."""
        version = strategy = None
        if version_id:
            version = store.get_version(version_id)
            if version is None:
                raise ApiError(404, "not_found", f"No strategy version '{version_id}'.")
            strategy = store.get_strategy(version["strategy_id"])
        elif strategy_id:
            strategy = _get_strategy(strategy_id)
            version = strategy["latest"]
        if version is not None:
            return strategy, version, version["spec"]
        if spec is not None:
            return None, None, spec
        raise ApiError(422, "validation_error", "Provide 'strategy_id', 'strategy_version_id' or 'spec'.")

    @app.post("/api/v1/backtests", status_code=202)
    def backtest(body: BacktestBody, response: Response, wait: float = Query(0, ge=0, le=300)) -> dict:
        """Queue a backtest and return the run (202). With ``wait`` > 0, block up to that many
        seconds; a finished run returns 201. Unknown symbols and invalid specs return 422."""
        strategy, version, spec_raw = _resolve_strategy(body.strategy_id, body.strategy_version_id, body.spec)
        spec, values = validate_spec(spec_raw, body.params)
        try:
            run_cfg = RunConfig.model_validate(body.run_config)
        except ValidationError as exc:
            raise _pydantic(exc, "run_config") from None
        run_id = new_id("run")
        folder = store.run_folder(run_id)
        args = (spec_raw, body.params, run_cfg.model_dump(mode="json"), str(folder))
        record = {
            "id": run_id,
            "strategy_id": strategy["id"] if strategy else None,
            "strategy_version_id": version["id"] if version else None,
            "strategy_name": spec.metadata.name,
            "version": version["version"] if version else None,
            "symbol": run_cfg.symbol.upper(),
            "start": run_cfg.start.isoformat(),
            "end": run_cfg.end.isoformat() if run_cfg.end else None,
            "params": values,
            "run_config": run_cfg.model_dump(mode="json"),
            "status": "queued",
            "progress": 0.0,
            "progress_msg": "Queued",
        }
        store.save_run(record)
        jobs.submit(run_id, args)
        if wait > 0:
            jobs.wait(run_id, wait)
        run = store.get_run(run_id)
        if run["status"] == "failed" and (run.get("error") or {}).get("type") == "DataError":
            err = run["error"]
            raise ApiError(424 if err["code"] == "data_unavailable" else 422, err["code"], err["message"],
                           [{"loc": ["run_config", "symbol"], "code": err["code"], "message": err["message"],
                             "hint": err.get("hint")}], detail=f"Run {run_id} recorded as failed.")
        if run["status"] in ("succeeded", "failed", "cancelled"):
            response.status_code = 201
        return run

    @app.post("/api/v1/runs/{run_id}/cancel")
    def cancel_run(run_id: str) -> dict:
        """Cancel a queued or running backtest."""
        _get_run(run_id)
        if not jobs.cancel(run_id):
            raise ApiError(409, "not_cancellable", "The run has already finished.")
        jobs.wait(run_id, 10)
        return _get_run(run_id)

    def _get_run(run_id: str) -> dict:
        """Fetch a run or raise 404."""
        run = store.get_run(run_id)
        if run is None:
            raise ApiError(404, "not_found", f"No run '{run_id}'.")
        return run

    @app.get("/api/v1/runs")
    def runs(strategy_id: str | None = None) -> list[dict]:
        """Run history, newest first."""
        return store.list_runs(strategy_id)

    @app.get("/api/v1/runs/{run_id}")
    def get_run(run_id: str) -> dict:
        """One run with metrics, warnings and manifest."""
        return _get_run(run_id)

    # Optimizations ------------------------------------------------------------------------------
    @app.post("/api/v1/optimizations", status_code=202)
    def create_optimization(body: OptimizationBody, response: Response, wait: float = Query(0, ge=0, le=600)) -> dict:
        """Queue a parameter optimization (always a background job; ``wait`` blocks up to N seconds)."""
        strategy, version, spec_raw = _resolve_strategy(body.strategy_id, body.strategy_version_id, body.spec)
        spec, _ = validate_spec(spec_raw)
        try:
            cfg = OptimizationConfig.model_validate(body.config)
        except ValidationError as exc:
            raise _pydantic(exc, "config") from None
        try:
            run_cfg = RunConfig.model_validate(body.run_config)
        except ValidationError as exc:
            raise _pydantic(exc, "run_config") from None
        try:
            dims = search_space(spec, cfg)
            size = grid_size(dims)
            if cfg.method == "grid" and size > MAX_GRID:
                raise SpaceError(f"The grid has {size:,} combinations (limit {MAX_GRID:,}); widen steps or use TPE/random.")
        except SpaceError as exc:
            raise ApiError(422, "invalid_search_space", str(exc),
                           [{"loc": ["config", "space"], "code": "invalid_search_space", "message": str(exc),
                             "hint": None}]) from None
        opt_id = new_id("opt")
        record = {
            "id": opt_id,
            "strategy_id": strategy["id"] if strategy else None,
            "strategy_version_id": version["id"] if version else None,
            "strategy_name": spec.metadata.name,
            "version": version["version"] if version else None,
            "symbol": run_cfg.symbol.upper(),
            "start": run_cfg.start.isoformat(),
            "end": run_cfg.end.isoformat() if run_cfg.end else None,
            "config": cfg.model_dump(mode="json"),
            "run_config": run_cfg.model_dump(mode="json"),
            "status": "queued",
            "progress": 0.0,
            "progress_msg": "Queued",
            "trials_done": 0,
        }
        store.save_optimization(record)
        jobs.submit(opt_id, (spec_raw, cfg.model_dump(mode="json"), run_cfg.model_dump(mode="json"), opt_id),
                    kind="optimization")
        if wait > 0:
            jobs.wait(opt_id, wait)
        opt = store.get_optimization(opt_id)
        if opt["status"] in ("succeeded", "failed", "cancelled"):
            response.status_code = 201
        return {**opt, "grid_size": size}

    def _get_opt(opt_id: str) -> dict:
        """Fetch an optimization or raise 404."""
        opt = store.get_optimization(opt_id)
        if opt is None:
            raise ApiError(404, "not_found", f"No optimization '{opt_id}'.")
        return opt

    @app.get("/api/v1/optimizations")
    def optimizations(strategy_id: str | None = None) -> list[dict]:
        """Optimization history, newest first."""
        return store.list_optimizations(strategy_id)

    @app.get("/api/v1/optimizations/{opt_id}")
    def get_optimization(opt_id: str) -> dict:
        """One optimization with its full summary (badge, best parameters, IS/OOS metrics, folds)."""
        return _get_opt(opt_id)

    @app.get("/api/v1/optimizations/{opt_id}/trials")
    def optimization_trials(opt_id: str, segment: str | None = Query(None, pattern="^(is|oos|neighborhood)$")) -> list[dict]:
        """Every evaluated parameter set (live while running)."""
        _get_opt(opt_id)
        return store.list_trials(opt_id, segment)

    @app.post("/api/v1/optimizations/{opt_id}/cancel")
    def cancel_optimization(opt_id: str) -> dict:
        """Cancel a queued or running optimization (completed trials are kept)."""
        _get_opt(opt_id)
        if not jobs.cancel(opt_id):
            raise ApiError(409, "not_cancellable", "The optimization has already finished.")
        jobs.wait(opt_id, 10)
        return _get_opt(opt_id)

    @app.post("/api/v1/optimizations/{opt_id}/promote", status_code=201)
    def promote(opt_id: str, body: PromoteBody) -> dict:
        """Save a parameter set as the defaults of a new strategy version (and optionally backtest it)."""
        opt = _get_opt(opt_id)
        if not opt.get("strategy_id"):
            raise ApiError(409, "no_strategy", "This optimization ran on an inline spec; save the strategy first.")
        strategy = _get_strategy(opt["strategy_id"])
        # Build on the version that was optimized, not whatever is latest: the parameters were tuned for its rules.
        base_version = store.get_version(opt["strategy_version_id"]) if opt.get("strategy_version_id") else None
        spec = copy.deepcopy((base_version or strategy["latest"])["spec"])
        params = dict(spec.get("parameters") or {})
        unknown = set(body.params) - set(params)
        if unknown:
            raise ApiError(422, "unknown_parameter", f"Unknown parameters: {sorted(unknown)}.")
        for name, value in body.params.items():
            p = dict(params[name])
            p["default"] = int(round(value)) if p["type"] == "int" else value
            params[name] = p
        spec["parameters"] = params
        validated, _ = validate_spec(spec)
        based_on = f" (based on v{base_version['version']})" if base_version else ""
        note = body.change_note or ("Promoted from optimization " + opt_id + based_on + ": "
                                    + ", ".join(f"{k}={v}" for k, v in body.params.items()))
        ver = store.add_version(strategy["id"], validated.model_dump(mode="json", by_alias=True, exclude_none=True), note)
        out: dict[str, Any] = {"version": ver, "run": None}
        if body.run_backtest:
            run_cfg = RunConfig.model_validate(opt["run_config"])
            run_id = new_id("run")
            store.save_run({
                "id": run_id, "strategy_id": strategy["id"], "strategy_version_id": ver["id"],
                "strategy_name": validated.metadata.name, "version": ver["version"], "symbol": run_cfg.symbol.upper(),
                "start": run_cfg.start.isoformat(), "end": run_cfg.end.isoformat() if run_cfg.end else None,
                "params": {**{k: v["default"] for k, v in params.items()}}, "run_config": run_cfg.model_dump(mode="json"),
                "status": "queued", "progress": 0.0, "progress_msg": "Queued",
            })
            jobs.submit(run_id, (ver["spec"], None, run_cfg.model_dump(mode="json"), str(store.run_folder(run_id))))
            out["run"] = store.get_run(run_id)
        return out

    @app.get("/api/v1/runs/{run_id}/report.xlsx")
    def run_xlsx(run_id: str) -> Response:
        """Excel report: summary, trade log, monthly returns, metrics, equity and assumptions."""
        run = _get_run(run_id)
        if run["status"] != "succeeded":
            raise ApiError(409, "run_not_succeeded", "Only succeeded runs can be exported.")
        content = build_workbook(run, store.run_folder(run_id))
        name = re.sub(r"[^A-Za-z0-9_.-]+", "_", f"{run['strategy_name']}_{run['symbol']}_{run_id}")[:120]
        return Response(content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="{name}.xlsx"'})

    # Symbols --------------------------------------------------------------------------------------
    @app.get("/api/v1/symbols/search")
    def symbols_search(q: str = Query(..., min_length=1, max_length=80), limit: int = Query(12, ge=1, le=50),
                       market: str | None = Query(None, pattern="^(US|IN)$"), online: bool = True) -> dict:
        """Fuzzy search on symbol or company name (US and NSE directory, Yahoo fallback when online)."""
        return {"query": q, "results": search_symbols(q, limit=limit, market=market, online=online and not inline),
                "directory_size": get_directory().count(), "directory_refreshing": get_directory().refreshing}

    @app.get("/api/v1/symbols/{symbol}")
    def symbol_details(symbol: str, online: bool = True) -> dict:
        """Details for one symbol: name, exchange, sector, market cap, currency, session times."""
        return symbol_info(symbol, online=online and not inline)

    @app.get("/api/v1/runs/{run_id}/{artifact}")
    def run_artifact(run_id: str, artifact: str, format: str = Query("json", pattern="^(json|csv)$")) -> Any:
        """A run's results file (trades, equity, fills, metrics) as JSON records or the stored CSV."""
        run = _get_run(run_id)
        if artifact == "prices":
            cfg = RunConfig.model_validate(run["run_config"])
            bars, first = load_bars(cfg.symbol, cfg.start, cfg.end, 0)
            b = bars.loc[bars.index >= first]
            return {"time": _ts_list(b.index), "open": _series(b["open"]), "high": _series(b["high"]),
                    "low": _series(b["low"]), "close": _series(b["close"])}
        files = run.get("files") or {}
        if artifact not in files:
            raise ApiError(404, "not_found", f"Run has no '{artifact}' file.", detail=f"Available: {sorted(files)}")
        path = store.run_folder(run_id) / files[artifact]
        if format == "csv":
            return FileResponse(path, media_type="text/csv", filename=f"{run_id}_{artifact}.csv")
        df = pd.read_csv(path)
        return JSONResponse(content=df.astype(object).where(df.notna(), None).to_dict(orient="records"))

    # Static GUI ----------------------------------------------------------------------
    if STATIC_DIR.exists():
        app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
    else:
        @app.get("/")
        def no_gui() -> dict:
            """Explain how to build the GUI when it is missing."""
            raise HTTPException(404, "GUI not built. Run: cd web && pnpm install && pnpm build")

    return app

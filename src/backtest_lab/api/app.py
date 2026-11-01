"""FastAPI application: REST API under /api/v1 plus the built web GUI at /.

No authentication in this first working version (local testing only); the
server binds to 127.0.0.1 by default. Errors follow RFC 9457 problem+json with
an ``errors`` list of ``{loc, code, message, hint}`` (docs/DESIGN.md §9.4).
"""

from __future__ import annotations

import datetime as dt
import multiprocessing as mp
import os
import time
from contextlib import asynccontextmanager
from concurrent.futures import ProcessPoolExecutor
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
from backtest_lab.presets import list_presets, load_preset
from backtest_lab.runner import run_and_store
from backtest_lab.settings import data_dir
from backtest_lab.spec.models import PRICE_FIELDS, RunConfig, StrategySpec
from backtest_lab.spec.validate import SpecError, SpecValidationError, validate_spec, warmup_bars
from backtest_lab.store.db import Store, new_id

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
    store = Store(root or data_dir())
    inline = inline_runs if inline_runs is not None else os.environ.get("BACKTEST_LAB_INLINE") == "1"
    pool: dict[str, ProcessPoolExecutor] = {}

    def executor() -> ProcessPoolExecutor:
        """Lazily create the worker pool (spawned processes, recycled periodically)."""
        if "p" not in pool:
            pool["p"] = ProcessPoolExecutor(max_workers=max(1, min(4, (os.cpu_count() or 2) - 1)),
                                            mp_context=mp.get_context("spawn"), max_tasks_per_child=50)
        return pool["p"]

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        """Stop worker processes on shutdown."""
        yield
        if "p" in pool:
            pool["p"].shutdown(cancel_futures=True)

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
                "metrics": METRIC_INFO, "timeframes": ["1d"]}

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
    @app.post("/api/v1/backtests", status_code=201)
    def backtest(body: BacktestBody) -> dict:
        """Run a backtest synchronously and store it; returns the run."""
        version = None
        strategy = None
        if body.strategy_version_id:
            version = store.get_version(body.strategy_version_id)
            if version is None:
                raise ApiError(404, "not_found", f"No strategy version '{body.strategy_version_id}'.")
            strategy = store.get_strategy(version["strategy_id"])
        elif body.strategy_id:
            strategy = _get_strategy(body.strategy_id)
            version = strategy["latest"]
        if version is not None:
            spec_raw = version["spec"]
        elif body.spec is not None:
            spec_raw = body.spec
        else:
            raise ApiError(422, "validation_error", "Provide 'strategy_id', 'strategy_version_id' or 'spec'.")
        spec, values = validate_spec(spec_raw, body.params)
        try:
            run_cfg = RunConfig.model_validate(body.run_config)
        except ValidationError as exc:
            raise _pydantic(exc, "run_config") from None
        run_id = new_id("run")
        folder = store.run_folder(run_id)
        args = (spec_raw, body.params, run_cfg.model_dump(mode="json"), str(folder))
        t0 = time.time()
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
        }
        try:
            result = run_and_store(*args) if inline else executor().submit(run_and_store, *args).result(timeout=600)
        except DataError as exc:
            raise _data_error(exc) from None
        except SpecValidationError as exc:
            raise _spec_errors(exc) from None
        except Exception as exc:
            store.save_run({**record, "status": "failed", "error": {"message": str(exc), "type": type(exc).__name__},
                            "duration_ms": int((time.time() - t0) * 1000)})
            raise ApiError(500, "run_failed", "The backtest failed.", detail=f"{type(exc).__name__}: {exc}") from None
        return store.save_run({**record, "status": "succeeded", **result,
                               "duration_ms": int((time.time() - t0) * 1000)})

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

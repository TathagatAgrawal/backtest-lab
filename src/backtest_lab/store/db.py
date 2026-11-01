"""SQLAlchemy persistence for strategies, immutable strategy versions and runs.

This first working version uses SQLite (single local user, no auth). The schema
mirrors docs/DESIGN.md §8 closely enough that moving to Postgres for the hosted
beta is a connection-string change plus Alembic migrations.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    create_engine,
    event,
    func,
    insert,
    inspect,
    select,
    text,
    update,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker


def _now() -> dt.datetime:
    """Current UTC time."""
    return dt.datetime.now(dt.UTC)


def new_id(prefix: str) -> str:
    """Generate a prefixed, sortable-enough unique id such as ``stg_...``."""
    return f"{prefix}_{dt.datetime.now(dt.UTC).strftime('%Y%m%d%H%M%S')}{uuid.uuid4().hex[:8]}"


def spec_hash(spec: dict) -> str:
    """SHA-256 of the canonical JSON form of a spec."""
    return "sha256:" + hashlib.sha256(json.dumps(spec, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class Base(DeclarativeBase):
    """Declarative base for all tables."""


class StrategyRow(Base):
    """A user strategy; its content lives in immutable versions."""

    __tablename__ = "strategies"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text)
    preset_id: Mapped[str | None] = mapped_column(String)
    latest_version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[dt.datetime] = mapped_column(default=_now)
    updated_at: Mapped[dt.datetime] = mapped_column(default=_now)


class VersionRow(Base):
    """An immutable snapshot of a strategy spec."""

    __tablename__ = "strategy_versions"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    strategy_id: Mapped[str] = mapped_column(ForeignKey("strategies.id"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    spec: Mapped[dict] = mapped_column(JSON)
    spec_hash: Mapped[str] = mapped_column(String)
    change_note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = mapped_column(default=_now)


class RunRow(Base):
    """One backtest run and its headline results; full results are CSV files."""

    __tablename__ = "runs"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    strategy_id: Mapped[str | None] = mapped_column(String, index=True)
    strategy_version_id: Mapped[str | None] = mapped_column(String)
    strategy_name: Mapped[str] = mapped_column(String)
    version: Mapped[int | None] = mapped_column(Integer)
    symbol: Mapped[str] = mapped_column(String)
    symbol_name: Mapped[str | None] = mapped_column(String)
    currency: Mapped[str | None] = mapped_column(String)
    start: Mapped[str] = mapped_column(String)
    end: Mapped[str | None] = mapped_column(String)
    params: Mapped[dict] = mapped_column(JSON)
    run_config: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String)  # queued | running | succeeded | failed | cancelled | interrupted
    progress: Mapped[float | None] = mapped_column(Float)
    progress_msg: Mapped[str | None] = mapped_column(String)
    error: Mapped[dict | None] = mapped_column(JSON)
    metrics: Mapped[dict | None] = mapped_column(JSON)
    benchmark_metrics: Mapped[dict | None] = mapped_column(JSON)
    warnings: Mapped[list | None] = mapped_column(JSON)
    manifest: Mapped[dict | None] = mapped_column(JSON)
    files: Mapped[dict | None] = mapped_column(JSON)
    total_return: Mapped[float | None] = mapped_column(Float)
    sharpe: Mapped[float | None] = mapped_column(Float)
    max_drawdown: Mapped[float | None] = mapped_column(Float)
    trades: Mapped[int | None] = mapped_column(Integer)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[dt.datetime] = mapped_column(default=_now, index=True)


class OptimizationRow(Base):
    """A parameter optimization of one strategy version on one symbol."""

    __tablename__ = "optimizations"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    strategy_id: Mapped[str | None] = mapped_column(String, index=True)
    strategy_version_id: Mapped[str | None] = mapped_column(String)
    strategy_name: Mapped[str] = mapped_column(String)
    version: Mapped[int | None] = mapped_column(Integer)
    symbol: Mapped[str] = mapped_column(String)
    symbol_name: Mapped[str | None] = mapped_column(String)
    currency: Mapped[str | None] = mapped_column(String)
    start: Mapped[str] = mapped_column(String)
    end: Mapped[str | None] = mapped_column(String)
    config: Mapped[dict] = mapped_column(JSON)
    run_config: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String)
    progress: Mapped[float | None] = mapped_column(Float)
    progress_msg: Mapped[str | None] = mapped_column(String)
    error: Mapped[dict | None] = mapped_column(JSON)
    summary: Mapped[dict | None] = mapped_column(JSON)
    trials_done: Mapped[int | None] = mapped_column(Integer)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[dt.datetime] = mapped_column(default=_now, index=True)


class TrialRow(Base):
    """One evaluated parameter set: an in-sample search trial, an out-of-sample check, or a neighbour."""

    __tablename__ = "optimization_trials"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    optimization_id: Mapped[str] = mapped_column(String, index=True)
    number: Mapped[int] = mapped_column(Integer)
    fold: Mapped[int] = mapped_column(Integer, default=0)
    segment: Mapped[str] = mapped_column(String)  # is | oos | neighborhood
    params: Mapped[dict] = mapped_column(JSON)
    metrics: Mapped[dict | None] = mapped_column(JSON)
    objective: Mapped[float | None] = mapped_column(Float)
    feasible: Mapped[bool] = mapped_column(Boolean, default=False)
    reason: Mapped[str | None] = mapped_column(String)


def _row_dict(row: Base) -> dict[str, Any]:
    """Convert an ORM row to a JSON-friendly dict."""
    out = {}
    for col in row.__table__.columns:
        v = getattr(row, col.name)
        out[col.name] = v.isoformat() if isinstance(v, dt.datetime) else v
    return out


class Store:
    """Repository facade over the SQLite database and the results folder."""

    def __init__(self, root: Path):
        """Open (and create if needed) the database under ``root``."""
        self.root = root
        self.results_dir = root / "results"
        self.results_dir.mkdir(parents=True, exist_ok=True)
        self.engine = create_engine(f"sqlite:///{root / 'backtest_lab.db'}", future=True,
                                    connect_args={"timeout": 30})

        @event.listens_for(self.engine, "connect")
        def _sqlite_pragmas(conn, _record) -> None:
            """WAL lets worker processes write trials while the API reads."""
            cur = conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA synchronous=NORMAL")
            cur.close()

        Base.metadata.create_all(self.engine)
        self._add_missing_columns()
        self.session = sessionmaker(self.engine, expire_on_commit=False)

    def _add_missing_columns(self) -> None:
        """Additive migration: add columns introduced after a database was created."""
        insp = inspect(self.engine)
        with self.engine.begin() as conn:
            for table in Base.metadata.sorted_tables:
                existing = {c["name"] for c in insp.get_columns(table.name)}
                for col in table.columns:
                    if col.name not in existing:
                        ddl = col.type.compile(dialect=self.engine.dialect)
                        conn.execute(text(f'ALTER TABLE {table.name} ADD COLUMN "{col.name}" {ddl}'))

    # Strategies -----------------------------------------------------------------
    def create_strategy(self, spec: dict, change_note: str | None = None) -> dict:
        """Create a strategy with version 1 of ``spec``."""
        meta = spec.get("metadata", {})
        with self.session.begin() as s:
            row = StrategyRow(id=new_id("stg"), name=meta.get("name", "Untitled"),
                              description=meta.get("description"), preset_id=meta.get("preset_id"))
            s.add(row)
            s.flush()
            s.add(VersionRow(id=new_id("stv"), strategy_id=row.id, version=1, spec=spec,
                             spec_hash=spec_hash(spec), change_note=change_note or "Created"))
        return self.get_strategy(row.id)

    def list_strategies(self) -> list[dict]:
        """List strategies, most recently updated first, with run counts."""
        with self.session() as s:
            rows = s.scalars(select(StrategyRow).order_by(StrategyRow.updated_at.desc())).all()
            counts = dict(s.execute(select(RunRow.strategy_id, func.count()).group_by(RunRow.strategy_id)).all())
            return [{**_row_dict(r), "runs": counts.get(r.id, 0)} for r in rows]

    def get_strategy(self, strategy_id: str) -> dict | None:
        """Return a strategy with its latest version's spec, or None."""
        with self.session() as s:
            row = s.get(StrategyRow, strategy_id)
            if row is None:
                return None
            ver = s.scalars(select(VersionRow).where(VersionRow.strategy_id == strategy_id,
                                                     VersionRow.version == row.latest_version)).one()
            return {**_row_dict(row), "latest": _row_dict(ver)}

    def list_versions(self, strategy_id: str) -> list[dict]:
        """Return all versions of a strategy, newest first."""
        with self.session() as s:
            rows = s.scalars(select(VersionRow).where(VersionRow.strategy_id == strategy_id)
                             .order_by(VersionRow.version.desc())).all()
            return [_row_dict(r) for r in rows]

    def get_version(self, version_id: str) -> dict | None:
        """Return one strategy version by id."""
        with self.session() as s:
            row = s.get(VersionRow, version_id)
            return _row_dict(row) if row else None

    def add_version(self, strategy_id: str, spec: dict, change_note: str | None) -> dict | None:
        """Append a new immutable version; returns None if the strategy does not exist.

        Saving a spec identical to the latest version is a no-op that returns the existing version.
        """
        with self.session.begin() as s:
            row = s.get(StrategyRow, strategy_id)
            if row is None:
                return None
            latest = s.scalars(select(VersionRow).where(VersionRow.strategy_id == strategy_id,
                                                        VersionRow.version == row.latest_version)).one()
            if latest.spec_hash == spec_hash(spec):
                return _row_dict(latest)
            row.latest_version += 1
            row.name = spec.get("metadata", {}).get("name", row.name)
            row.description = spec.get("metadata", {}).get("description")
            row.updated_at = _now()
            ver = VersionRow(id=new_id("stv"), strategy_id=strategy_id, version=row.latest_version, spec=spec,
                             spec_hash=spec_hash(spec), change_note=change_note)
            s.add(ver)
            s.flush()
            return _row_dict(ver)

    def delete_strategy(self, strategy_id: str) -> bool:
        """Delete a strategy and its versions (runs are kept in history)."""
        with self.session.begin() as s:
            row = s.get(StrategyRow, strategy_id)
            if row is None:
                return False
            for v in s.scalars(select(VersionRow).where(VersionRow.strategy_id == strategy_id)).all():
                s.delete(v)
            s.delete(row)
            return True

    # Runs -----------------------------------------------------------------------------
    def save_run(self, run: dict) -> dict:
        """Insert a run (queued, or already finished)."""
        metrics = run.get("metrics") or {}
        with self.session.begin() as s:
            row = RunRow(**run, total_return=metrics.get("total_return"), sharpe=metrics.get("sharpe"),
                         max_drawdown=metrics.get("max_drawdown"), trades=metrics.get("trades"))
            s.add(row)
        return self.get_run(run["id"])

    def update_run(self, run_id: str, **fields) -> dict | None:
        """Update fields of a run; headline metric columns follow ``metrics`` when given."""
        metrics = fields.get("metrics")
        if metrics:
            fields.update(total_return=metrics.get("total_return"), sharpe=metrics.get("sharpe"),
                          max_drawdown=metrics.get("max_drawdown"), trades=metrics.get("trades"))
        with self.session.begin() as s:
            s.execute(update(RunRow).where(RunRow.id == run_id).values(**fields))
        return self.get_run(run_id)

    def mark_interrupted(self) -> int:
        """Mark runs and optimizations left queued/running by a previous server process as interrupted."""
        n = 0
        with self.session.begin() as s:
            for model in (RunRow, OptimizationRow):
                res = s.execute(update(model).where(model.status.in_(["queued", "running"]))
                                .values(status="interrupted", progress_msg="Server restarted before it finished."))
                n += res.rowcount
        return n

    # Optimizations -------------------------------------------------------------------------
    def save_optimization(self, opt: dict) -> dict:
        """Insert an optimization record."""
        with self.session.begin() as s:
            s.add(OptimizationRow(**opt))
        return self.get_optimization(opt["id"])

    def update_optimization(self, opt_id: str, **fields) -> dict | None:
        """Update fields of an optimization."""
        with self.session.begin() as s:
            s.execute(update(OptimizationRow).where(OptimizationRow.id == opt_id).values(**fields))
        return self.get_optimization(opt_id)

    def get_optimization(self, opt_id: str) -> dict | None:
        """Return one optimization by id."""
        with self.session() as s:
            row = s.get(OptimizationRow, opt_id)
            return _row_dict(row) if row else None

    def list_optimizations(self, strategy_id: str | None = None, limit: int = 200) -> list[dict]:
        """Optimizations, newest first (summary trimmed to the headline fields)."""
        with self.session() as s:
            q = select(OptimizationRow).order_by(OptimizationRow.created_at.desc()).limit(limit)
            if strategy_id:
                q = q.where(OptimizationRow.strategy_id == strategy_id)
            out = []
            for r in s.scalars(q).all():
                d = _row_dict(r)
                summ = d.get("summary") or {}
                d["summary"] = {k: summ.get(k) for k in ("badge", "best_params", "best_is", "oos", "objective")}
                out.append(d)
            return out

    def add_trials(self, opt_id: str, trials: list[dict]) -> None:
        """Append evaluated trials."""
        if not trials:
            return
        with self.session.begin() as s:
            s.execute(insert(TrialRow), [{**t, "optimization_id": opt_id} for t in trials])

    def list_trials(self, opt_id: str, segment: str | None = None) -> list[dict]:
        """All trials of an optimization in evaluation order."""
        with self.session() as s:
            q = select(TrialRow).where(TrialRow.optimization_id == opt_id).order_by(TrialRow.id)
            if segment:
                q = q.where(TrialRow.segment == segment)
            return [{k: v for k, v in _row_dict(r).items() if k != "optimization_id"} for r in s.scalars(q).all()]

    def get_run(self, run_id: str) -> dict | None:
        """Return one run by id."""
        with self.session() as s:
            row = s.get(RunRow, run_id)
            return _row_dict(row) if row else None

    def list_runs(self, strategy_id: str | None = None, limit: int = 200) -> list[dict]:
        """List runs (newest first) without the bulky manifest."""
        with self.session() as s:
            q = select(RunRow).order_by(RunRow.created_at.desc()).limit(limit)
            if strategy_id:
                q = q.where(RunRow.strategy_id == strategy_id)
            return [{k: v for k, v in _row_dict(r).items() if k != "manifest"} for r in s.scalars(q).all()]

    def run_folder(self, run_id: str) -> Path:
        """Folder holding a run's CSV files."""
        return self.results_dir / run_id

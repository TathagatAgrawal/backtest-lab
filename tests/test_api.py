"""API end-to-end tests with synthetic data and in-process runs."""

import io

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backtest_lab.api.app import create_app


@pytest.fixture
def client(fake_data, tmp_path):
    """A test client over a fresh data directory."""
    return TestClient(create_app(root=tmp_path, inline_runs=True))


def test_catalog_and_presets(client):
    """Catalog and presets are discoverable."""
    cat = client.get("/api/v1/catalog").json()
    assert any(i["fn"] == "BBANDS" and i["outputs"] == ["upper", "middle", "lower"] for i in cat["indicators"])
    presets = client.get("/api/v1/presets").json()
    assert [p["id"] for p in presets][:2] == ["buy_and_hold", "sma_crossover"]
    assert "tutorial" in client.get("/api/v1/presets/sma_crossover").json()


def test_clone_edit_preview_backtest_flow(client):
    """Clone a preset, save a new version, preview signals, run, and fetch CSV results."""
    s = client.post("/api/v1/strategies", json={"from_preset": "sma_crossover"}).json()
    spec = s["latest"]["spec"]
    spec["parameters"]["fast"]["default"] = 20
    spec["parameters"]["slow"]["default"] = 60
    v = client.post(f"/api/v1/strategies/{s['id']}/versions", json={"spec": spec, "change_note": "faster"})
    assert v.status_code == 201 and v.json()["version"] == 2

    prev = client.post("/api/v1/preview", json={"spec": spec, "symbol": "SPY", "start": "2016-01-01"}).json()
    assert len(prev["bars"]["time"]) == len(prev["indicators"]["sma_fast"]) > 100

    r = client.post("/api/v1/backtests", json={"strategy_id": s["id"], "run_config": {"symbol": "SPY", "start": "2016-01-01"}})
    assert r.status_code == 201, r.text
    run = r.json()
    assert run["status"] == "succeeded" and run["version"] == 2 and run["metrics"]["trades"] > 0
    assert run["params"]["fast"] == 20

    csv = client.get(f"/api/v1/runs/{run['id']}/trades?format=csv")
    assert csv.headers["content-type"].startswith("text/csv")
    trades = pd.read_csv(io.StringIO(csv.text))
    assert len(trades) == run["metrics"]["trades"]
    assert trades["entry_time"].str.endswith("Z").all()
    eq = client.get(f"/api/v1/runs/{run['id']}/equity").json()
    assert {"timestamp", "equity", "benchmark_equity", "drawdown_pct"} <= set(eq[0])
    assert client.get("/api/v1/runs").json()[0]["id"] == run["id"]


def test_validation_errors_are_problem_json(client):
    """Invalid specs return 422 problem+json with located, hinted errors."""
    spec = client.get("/api/v1/presets/sma_crossover").json()["spec"]
    spec["indicators"][0]["params"]["length"] = {"param": "fats"}
    r = client.post("/api/v1/strategies:validate", json={"spec": spec})
    assert r.status_code == 422 and r.headers["content-type"] == "application/problem+json"
    err = r.json()["errors"][0]
    assert err["code"] == "unknown_parameter" and "fast" in err["hint"]


def test_unknown_symbol(client):
    """Unknown symbols give a clear error."""
    spec = client.get("/api/v1/presets/buy_and_hold").json()["spec"]
    r = client.post("/api/v1/backtests", json={"spec": spec, "run_config": {"symbol": "NOPE"}})
    assert r.status_code == 422 and r.json()["code"] == "unknown_symbol"


def test_optimization_flow(client):
    """Optimize a cloned preset, inspect trials, then promote the best parameters into a new version."""
    s = client.post("/api/v1/strategies", json={"from_preset": "sma_crossover"}).json()
    body = {
        "strategy_id": s["id"],
        "config": {"method": "grid", "objective": "sharpe", "top_k": 1,
                   "space": {"fast": {"min": 10, "max": 20, "step": 10}, "slow": {"min": 50, "max": 100, "step": 50},
                             "sl_pct": {"include": False}},
                   "validation": {"mode": "holdout", "train_fraction": 0.7}},
        "run_config": {"symbol": "SPY", "start": "2015-06-01"},
    }
    r = client.post("/api/v1/optimizations?wait=120", json=body)
    assert r.status_code == 201, r.text
    opt = r.json()
    assert opt["status"] == "succeeded", opt.get("error")
    assert opt["grid_size"] == 4 and opt["summary"]["badge"]["level"]
    trials = client.get(f"/api/v1/optimizations/{opt['id']}/trials?segment=is").json()
    assert len(trials) == 4
    best = opt["summary"]["best_params"]
    p = client.post(f"/api/v1/optimizations/{opt['id']}/promote", json={"params": best}).json()
    assert p["version"]["version"] == 2
    assert p["version"]["spec"]["parameters"]["fast"]["default"] == best["fast"]
    assert p["run"]["status"] == "succeeded" and p["run"]["params"]["fast"] == best["fast"]
    assert client.get("/api/v1/optimizations").json()[0]["id"] == opt["id"]


def test_optimization_rejects_bad_space(client):
    """Unknown parameters in the search space give a located 422."""
    spec = client.get("/api/v1/presets/sma_crossover").json()["spec"]
    r = client.post("/api/v1/optimizations", json={"spec": spec, "config": {"space": {"nope": {}}},
                                                     "run_config": {"symbol": "SPY"}})
    assert r.status_code == 422 and r.json()["code"] == "invalid_search_space"


def test_promote_builds_on_the_optimized_version(client):
    """Promoting uses the optimized version's rules even if the strategy changed since."""
    s = client.post("/api/v1/strategies", json={"from_preset": "sma_crossover"}).json()
    body = {"strategy_id": s["id"],
            "config": {"method": "grid", "top_k": 0, "validation": {"mode": "none"},
                       "space": {"fast": {"min": 10, "max": 20, "step": 10}, "slow": {"min": 50, "max": 50},
                                 "sl_pct": {"include": False}}},
            "run_config": {"symbol": "SPY", "start": "2015-06-01"}}
    opt = client.post("/api/v1/optimizations?wait=120", json=body).json()
    edited = s["latest"]["spec"]
    edited["metadata"]["name"] = "Edited after optimizing"
    edited["risk"]["stop_loss"] = None
    client.post(f"/api/v1/strategies/{s['id']}/versions", json={"spec": edited})
    p = client.post(f"/api/v1/optimizations/{opt['id']}/promote",
                    json={"params": opt["summary"]["best_params"], "run_backtest": False}).json()
    assert p["version"]["version"] == 3
    assert p["version"]["spec"]["metadata"]["name"] == "SMA Crossover"
    assert p["version"]["spec"]["risk"]["stop_loss"] is not None
    assert "based on v1" in p["version"]["change_note"]

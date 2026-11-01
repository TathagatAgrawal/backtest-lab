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

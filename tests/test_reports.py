"""Excel export and currency handling, end to end through the API (synthetic data)."""

import io

import openpyxl
import pytest
from fastapi.testclient import TestClient

from backtest_lab.api.app import create_app
from backtest_lab.data.bars import normalize
from tests.conftest import random_walk


@pytest.fixture
def client(fake_data, tmp_path):
    """API client with an Indian symbol (stamped with NSE session times) in the synthetic data set."""
    rw = random_walk(1200, seed=9)
    rw.index = rw.index.tz_convert("America/New_York").tz_localize(None).normalize()  # back to trading dates
    fake_data["INFY.NS"] = normalize(rw, "INFY.NS")
    return TestClient(create_app(root=tmp_path, inline_runs=True))


def _run(client, symbol: str, name: str = "SMA test") -> dict:
    """Clone the SMA preset under ``name`` and run it on ``symbol``."""
    spec = client.get("/api/v1/presets/sma_crossover").json()["spec"]
    spec["metadata"]["name"] = name
    spec["parameters"]["fast"]["default"] = 20
    spec["parameters"]["slow"]["default"] = 60
    r = client.post("/api/v1/backtests?wait=60", json={"spec": spec, "run_config": {"symbol": symbol, "start": "2016-01-01"}})
    assert r.status_code == 201, r.text
    run = r.json()
    assert run["status"] == "succeeded", run.get("error")
    return run


def test_indian_symbol_runs_in_inr(client):
    """NSE symbols are simulated and reported in INR."""
    run = _run(client, "INFY.NS")
    assert run["currency"] == "INR" and run["manifest"]["currency"] == "INR"
    assert run["metrics"]["trades"] > 0


def test_excel_report_contents(client):
    """The workbook has every sheet, a trade row per trade, numeric cells, and inert user text."""
    run = _run(client, "SPY", name='=HYPERLINK("http://evil","x")')
    resp = client.get(f"/api/v1/runs/{run['id']}/report.xlsx")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("application/vnd.openxmlformats")
    wb = openpyxl.load_workbook(io.BytesIO(resp.content))
    assert wb.sheetnames == ["Summary", "Equity", "Trade Log", "Monthly Returns", "Metrics", "Assumptions"]
    title = wb["Summary"]["A1"]
    assert title.data_type == "s" and title.value.startswith("=HYPERLINK")  # stored as text, not a formula
    trades = wb["Trade Log"]
    data_rows = [r for r in trades.iter_rows(min_row=2, values_only=True) if isinstance(r[0], (int, float))]
    assert len(data_rows) == run["metrics"]["trades"]
    header = [c.value for c in trades[1]]
    pnl = header.index("Net P&L")
    assert all(isinstance(r[pnl], float) for r in data_rows)
    assert "Trades" in trades.tables
    assert wb["Equity"].max_row > 100


def test_export_requires_succeeded_run(client):
    """Unknown runs 404."""
    assert client.get("/api/v1/runs/run_missing/report.xlsx").status_code == 404

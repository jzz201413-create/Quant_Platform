from pathlib import Path
import json
import time

from fastapi.testclient import TestClient
from quant_factor.dashboard.app import create_app
from test_research import make_provider

HEADERS = {"X-Quant-Factor": "dashboard"}


def wait_job(client, job_id):
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        state = client.get(f"/api/jobs/{job_id}").json()
        if state["status"] not in {"QUEUED", "RUNNING"}:
            assert state["status"] == "SUCCESS", state.get("log", state)
            return state
        time.sleep(.15)
    raise AssertionError("Dashboard job did not finish")


def test_dashboard_end_to_end(tmp_path):
    provider = tmp_path / "provider"
    dates = make_provider(provider)
    segments = {key: [str(dates[a].date()), str(dates[b].date())]
                for key, a, b in [("train", 0, 79), ("valid", 80, 109), ("test", 110, 139)]}
    root = tmp_path / "runs"
    app = create_app(root)
    with TestClient(app, base_url="http://127.0.0.1:8766") as client:
        assert client.get("/").status_code == 200
        assert "Quant_Factor" in client.get("/").text
        assert client.get("/api/info").json()["max_workers"] == 1
        assert client.get("/api/runs").json() == []
        assert client.get("/api/info", headers={"Host": "example.com"}).status_code == 400
        assert client.post("/api/mine", json={}).status_code == 403
        assert client.post("/api/mine", json={}, headers={**HEADERS, "Origin": "https://evil.example"}).status_code == 403
        assert client.post("/api/mine", json={}, headers=HEADERS).status_code == 422
        config = {"provider_uri": str(provider), "segments": segments,
                  "instruments": "all", "data_version": "dashboard-test", "min_assets": 5,
                  "min_days": 10, "min_coverage": .8, "top_k": 5, "alpha158": False,
                  "windows": [5, 20], "kernels": 1}
        response = client.post("/api/mine", json=config, headers=HEADERS)
        assert response.status_code == 202, response.text
        mine = wait_job(client, response.json()["id"])
        study = mine["run"]
        manifest = client.get(f"/api/runs/{study}").json()
        assert manifest["selected_count"] > 0
        result = client.get(f"/api/runs/{study}/report/single_factor_report.csv?limit=2")
        assert result.status_code == 200, result.text
        assert result.json()["total"] > 0
        assert len(result.json()["rows"]) == 2
        assert client.get(f"/api/runs/{study}/report/factors.parquet").status_code == 404
        (root / "outside").symlink_to(provider, target_is_directory=True)
        assert client.get("/api/runs/outside").status_code == 404
        response = client.post("/api/model", json={"study": study, "models": ["ridge"],
                                                  "seed": 42, "threads": 1, "min_assets": 5},
                               headers=HEADERS)
        assert response.status_code == 202, response.text
        model = wait_job(client, response.json()["id"])
        comparison = client.get(f"/api/runs/{model['run']}/report/model_comparison.csv")
        assert comparison.status_code == 200
        assert comparison.json()["total"] == 1
        assert len(client.get("/api/runs").json()) == 2
        assert len(client.get("/api/jobs").json()) == 2
    with TestClient(create_app(root), base_url="http://127.0.0.1:8766") as reopened:
        assert all(j["status"] == "SUCCESS" for j in reopened.get("/api/jobs").json())
        assert len(reopened.get("/api/runs").json()) == 2

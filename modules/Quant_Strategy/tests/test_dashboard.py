from dataclasses import asdict
from pathlib import Path
import time
from fastapi.testclient import TestClient
from quant_strategy.dashboard import create_app
from quant_strategy.research import _safe
from test_strategy import make_run

def test_dashboard_actual_research_job(tmp_path):
    config=make_run(tmp_path/"inputs")
    root=tmp_path/"runs"
    app=create_app(root,input_base=tmp_path)
    with TestClient(app,base_url="http://localhost") as client:
        assert client.get("/api/health").json()["module"]=="Quant_strategy"
        assert "AI 分析资料" in client.get("/").text
        assert client.post("/api/inspect-model",json={"model_run":str(config.model_run)}).json()["models"]==["good","bad"]
        assert client.post("/api/jobs",json=_safe(asdict(config)),headers={"Origin":"https://bad.example"}).status_code==403
        r=client.post("/api/jobs",json=_safe(asdict(config)))
        assert r.status_code==202, r.text
        id=r.json()["job_id"]
        deadline=time.monotonic()+30
        while time.monotonic()<deadline:
            status=client.get(f"/api/jobs/{id}").json()
            if status["status"] not in {"QUEUED","RUNNING"}:break
            time.sleep(.05)
        assert status["status"]=="SUCCESS",status
        assert client.get("/api/runs").json()[0]["id"]==id
        run=client.get(f"/api/runs/{id}").json()
        assert run["evidence"]["status"]=="HISTORICAL_RESEARCH_CANDIDATE"
        assert "test_selected" in run["tables"]
        assert "frozen_policy.json" in run["files"]
        assert "严谨" in client.get(f"/api/runs/{id}/artifact",params={"name":"analysis_prompt.md"}).text
        assert client.get(f"/api/runs/{id}/artifact",params={"name":"../../manifest.json"}).status_code==404
    app.state.jobs.executor.shutdown(wait=True)

def test_restart_interrupted_state(tmp_path):
    root=tmp_path/"runs";d=root/".dashboard_jobs";d.mkdir(parents=True)
    (d/"jobs.json").write_text('[{"job_id":"old","status":"RUNNING","created_at":"2025-01-01"}]')
    app=create_app(root)
    assert app.state.jobs.get("old")["status"]=="INTERRUPTED"
    app.state.jobs.executor.shutdown(wait=True)

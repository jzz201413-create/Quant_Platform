import json,os,re
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from quant_platform.dashboard import create_app
from quant_platform.market_expert_api import ExpertService
from quant_platform.service import ResearchService
from quant_platform.config import Modules

@pytest.fixture
def client(tmp_path):
    svc=ResearchService(tmp_path/"work",Modules(tmp_path/"modules"))
    python=os.environ.get("QUANT_EXPERT_TEST_PYTHON")
    if not python or not Path(python).is_file():
        pytest.skip("Local Factor interpreter required for expert integration")
    c=TestClient(create_app(svc,expert=ExpertService(python_path=python)))
    yield c
    svc.executor.shutdown(wait=True)

def header(c):
    html=c.get("/").text
    assert all('data-tab="'+x+'"' in html for x in ("data","factorpanel","strategypanel","codexpanel","expertpanel"))
    token=re.search(r'const token="([^"]+)"',html).group(1)
    return {"X-Quant-Session":token}

def test_expert_examples_validate_compare_evaluate(client):
    h=header(client)
    ex=client.get("/api/expert/examples").json()
    assert ex["available"] and ex["mode"]=="SYNTHETIC_ONLY"
    p,q=ex["frozen_examples"]
    v=client.post("/api/expert/validate",json={"profile":p},headers=h)
    assert v.status_code==200 and v.json()["real_allowed"] is False
    e=client.post("/api/expert/evaluate",json={"profile":q},headers=h)
    assert e.status_code==200,e.text
    card=e.json();assert card["execution_allowed"] is False and card["overlay"]["status"]=="DISABLED"
    r=client.post("/api/expert/compare",json={"profile":p,"other":q},headers=h)
    assert r.status_code==200,r.text
    d=r.json()["differences"]
    assert d["same_input_sha"]==card["input_sha"] and d["snapshots"][1]==card["snapshot_hash"]
    assert d["before_axes"][0]["status"]=="LIQUIDITY_STRESS" and d["after_axes"][0]["status"]=="NO_EXTREME"
    assert d["before_axes"][1:]==d["after_axes"][1:] and d["observed_cost_proxy_change_or_unknown"]=="UNKNOWN"
    assert d["observed_risk_exposure_change"]=="DISABLED" and isinstance(d["assumptions"],list) and d["assumptions"]

def test_expert_reject_inputs(client):
    h=header(client);p=client.get("/api/expert/examples").json()["frozen_examples"][0]
    assert client.post("/api/expert/validate",json={"profile":p}).status_code==403
    assert client.post("/api/expert/validate",json={"profile":p},headers={**h,"origin":"https://evil.test"}).status_code==403
    assert client.post("/api/expert/run",json={"profile":p},headers=h).status_code==404
    assert client.post("/api/expert/validate",content="{}",headers=h).status_code==415
    assert client.post("/api/expert/validate",content=b"x"*131073,headers={**h,"Content-Type":"application/json"}).status_code==413
    r=client.post("/api/expert/validate",content='{"profile":{},"profile":{}}',headers={**h,"Content-Type":"application/json"})
    assert r.status_code==422 and r.json()["detail"]["error"]=="DUPLICATE_ID"
    p["gates"]["mode"]="REAL"
    r=client.post("/api/expert/evaluate",json={"profile":p},headers=h)
    assert r.status_code==422
    r=client.post("/api/expert/evaluate",json={"profile_path":"../../private.json"},headers=h)
    assert r.status_code==422
    assert client.get("/api/profiles").status_code==200 and client.get("/api/runs").status_code==200

def test_disabled_expert_does_not_break_platform(tmp_path):
    svc=ResearchService(tmp_path/"work",Modules(tmp_path/"missing"))
    c=TestClient(create_app(svc))
    assert c.get("/api/expert/examples").json()["available"] is False
    assert c.get("/").status_code==200 and c.get("/api/profiles").status_code==200
    svc.executor.shutdown(wait=True)

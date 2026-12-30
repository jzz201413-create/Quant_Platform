import copy, hashlib,json,re,subprocess,sys
from pathlib import Path
from fastapi.testclient import TestClient
from quant_platform.dashboard import create_app
from quant_platform.market_expert_api import ExpertService, ExpertError
from quant_platform.service import ResearchService
from quant_platform.config import Modules
from quant_platform.market_expert.constraint_bridge import constraint_examples, evaluate_intent,CORE_SHA256

def fixture():return constraint_examples()["fixture"]
def client(tmp_path,enabled):
    s=ResearchService(tmp_path/"work",Modules(tmp_path/"missing"))
    c=TestClient(create_app(s,expert_constraints=enabled))
    try:
        yield c
    finally:
        s.executor.shutdown(wait=True)
def header(c):
    html=c.get("/").text
    assert all('data-tab="'+x+'"' in html for x in ("data","factorpanel","strategypanel","codexpanel","expertpanel"))
    return {"X-Quant-Session":re.search(r'const token="([^"]+)"',html).group(1)}
def test_flag_disabled_default(tmp_path):
    for c in client(tmp_path,False):
        assert "constraint_sandbox" not in c.get("/api/expert/examples").json()
        assert c.post("/api/expert/evaluate_intent",json=fixture(),headers=header(c)).status_code==404
        assert c.get("/api/profiles").status_code==200
def test_flag_active_and_partial(tmp_path):
    for c in client(tmp_path,True):
        ex=c.get("/api/expert/examples").json()["constraint_sandbox"]
        assert ex["feature_enabled"] is True and ex["execution_allowed"] is False and ex["core_sha256"]==CORE_SHA256
        raw=json.dumps(ex["fixture"],ensure_ascii=False).encode()
        h=header(c)|{"Content-Type":"application/json"}
        a=c.post("/api/expert/evaluate_intent",content=raw,headers=h)
        assert a.status_code==200,a.text
        d=a.json();assert d==evaluate_intent(raw) and d["execution_allowed"] is False
        assert d["ON"]["allocated"]=="1050.00" and d["ON"]["cash"]=="8950.00"
        audit=d.pop("audit");assert audit["input_sha256"]==hashlib.sha256(raw).hexdigest()
        assert audit["response_sha256"]==hashlib.sha256(json.dumps(d,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()).hexdigest()
        p=fixture();p["risk"]["gross_cap"]=None
        x=c.post("/api/expert/evaluate_intent",json=p,headers=h).json()
        assert x["status"]=="ABSTAIN_PARTIAL" and x["ON"] is None
        p=fixture();p.pop("enabled")
        x=c.post("/api/expert/evaluate_intent",json=p,headers=h).json()
        assert x["status"]=="DISABLED" and x["ON"] is None
def test_flag_security(tmp_path):
    for c in client(tmp_path,True):
        h=header(c)
        assert c.post("/api/expert/evaluate_intent",json=fixture()).status_code==403
        assert c.post("/api/expert/evaluate_intent",json=fixture(),headers=h|{"origin":"https://evil.test"}).status_code==403
        assert c.post("/api/expert/evaluate_intent",content="{}",headers=h).status_code==415
        assert c.post("/api/expert/evaluate_intent",content=b"x"*131073,headers=h|{"Content-Type":"application/json"}).status_code==413
        assert c.post("/api/expert/evaluate_intent",content=b'{"mode":"REAL","mode":"SYNTHETIC_ONLY"}',headers=h|{"Content-Type":"application/json"}).status_code==422
        for key,val in [("mode","REAL"),("intent","SELL"),("prior_positions",{}),("order",True),("path","../../private"),("network","http://bad")]:
            p=fixture();p[key]=val
            assert c.post("/api/expert/evaluate_intent",json=p,headers=h).status_code==422
        assert c.post("/api/expert/execute",json=fixture(),headers=h).status_code==404
def test_actual_cli_flag_and_equivalence():
    raw=json.dumps(fixture()).encode()
    cmd=[sys.executable,"-B","-m","quant_platform.market_expert.cli","evaluate_intent"]
    fail=subprocess.run(cmd,input=raw,capture_output=True,timeout=30)
    assert fail.returncode==2
    ok=subprocess.run(cmd+["--enable-constraints"],input=raw,capture_output=True,timeout=30)
    assert ok.returncode==0,ok.stderr
    assert json.loads(ok.stdout)==evaluate_intent(raw)
    bad=fixture();bad["intent"]="SELL"
    fail=subprocess.run(cmd+["--enable-constraints"],input=json.dumps(bad).encode(),capture_output=True,timeout=30)
    assert fail.returncode==2
def test_direct_service_flag_disabled():
    a=ExpertService(constraint_enabled=False)
    try:a.run("evaluate_intent",json.dumps(fixture()).encode())
    except ExpertError:pass
    else:raise AssertionError("disabled accepted")

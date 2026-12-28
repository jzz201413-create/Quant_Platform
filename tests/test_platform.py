from pathlib import Path
import json
import pytest
from fastapi.testclient import TestClient
from quant_platform.config import validate_name,normalize_profile,register_profile,Modules
from quant_platform.registry import Registry
from quant_platform.util import write_json,sha256,checked_manifest,stable_hash
from quant_platform.workflow import input_inventory,reserve
from quant_platform.service import ResearchService
from quant_platform.dashboard import create_app
from quant_platform.mcp_server import build_server

@pytest.fixture
def profile(tmp_path):
    for folder in ("raw","qfq"):
        (tmp_path/folder).mkdir();(tmp_path/folder/"A.parquet").write_bytes(b"data")
    return {"schema_version":1,"data":{"raw_dir":"raw","qfq_dir":"qfq","data_version":"sample"},"segments":{"train":["2022-01-01","2024-12-31"],"valid":["2025-01-01","2025-12-31"],"test":["2026-01-01","2026-12-28"]}}

@pytest.mark.parametrize("name",["../abc","a/b","a..b","", "a"*81,"$run"])
def test_reject_name(name):
    with pytest.raises(ValueError):validate_name(name)
def test_profile_and_duplicate(tmp_path,profile):
    p=tmp_path/"p.json";write_json(p,profile)
    workspace=tmp_path/"work"
    path=register_profile(workspace,"pilot",p)
    assert json.loads(path.read_text())["data"]["raw_dir"]==str(tmp_path/"raw")
    with pytest.raises(FileExistsError):register_profile(workspace,"pilot",p)
def test_overlap(tmp_path,profile):
    profile["segments"]["valid"][0]="2023-01-01"
    with pytest.raises(ValueError):normalize_profile(profile,tmp_path)
def test_unknown_field(tmp_path,profile):
    profile["model"]={"command":"echo unsafe"}
    with pytest.raises(ValueError):normalize_profile(profile,tmp_path)
def test_bad_universe(tmp_path,profile):
    d=normalize_profile(profile,tmp_path)["data"];(tmp_path/"raw/B.parquet").write_bytes(b"x")
    with pytest.raises(ValueError):input_inventory(d)
def test_pit_requires_events(tmp_path,profile):
    profile["factor"]={"fundamental_fields":["foo"]}
    with pytest.raises(ValueError):normalize_profile(profile,tmp_path)
def test_time_convention(tmp_path,profile):
    profile["factor"]={"entry_lag":0}
    with pytest.raises(ValueError):normalize_profile(profile,tmp_path)
def test_registry_and_lock(tmp_path):
    r=Registry(tmp_path);r.create("run","pilot");r.status("run","RUNNING");r.start_stage("run",0,"data")
    r.finish_stage("run","data","COMPLETE","data-1","checksum","data")
    r.status("run","COMPLETE","NO_VALIDATION_CANDIDATE")
    assert r.get("run")["message"]=="NO_VALIDATION_CANDIDATE"
    with reserve(tmp_path):
        with pytest.raises(RuntimeError):
            with reserve(tmp_path):pass
def test_manifest_tamper(tmp_path):
    p=tmp_path/"file.csv";p.write_text("a")
    write_json(tmp_path/"manifest.json",{"checksums":{"file.csv":sha256(p)}})
    checked_manifest(tmp_path);p.write_text("b")
    with pytest.raises(ValueError):checked_manifest(tmp_path)
def test_manifest_escape(tmp_path):
    p=tmp_path/"outside";p.write_text("secret");root=tmp_path/"stage";root.mkdir()
    write_json(root/"manifest.json",{"checksums":{"../outside":sha256(p)}})
    with pytest.raises(ValueError):checked_manifest(root)
@pytest.fixture
def service(tmp_path):
    s=ResearchService(tmp_path,Modules(tmp_path/"modules"))
    r=s.registry;r.create("run","demo");r.start_stage("run",3,"strategy")
    p=tmp_path/"runs/run/strategy";p.mkdir(parents=True)
    write_json(p/"ai_evidence.json",{"status":"NO_VALIDATION_CANDIDATE","candidate_count":256,"test_evaluated":False,"private_path":"/secret"})
    write_json(p/"manifest.json",{"checksums":{"ai_evidence.json":sha256(p/"ai_evidence.json")}})
    r.finish_stage("run","strategy","COMPLETE","artifact",sha256(p/"manifest.json"),"strategy")
    r.status("run","COMPLETE","NO_VALIDATION_CANDIDATE")
    yield s
    s.executor.shutdown(wait=True)
def test_service_scoped(service):
    ev=service.research_evidence("run");assert ev["candidate_count"]==256 and ev["test_evaluated"] is False
    assert "private_path" not in ev
    with pytest.raises(ValueError):service.research_evidence("../run")
def test_service_tamper(service):
    p=service.workspace/"runs/run/strategy/ai_evidence.json";p.write_text("{}")
    with pytest.raises(ValueError):service.research_evidence("run")
def test_http(service):
    client=TestClient(create_app(service))
    assert client.get("/").status_code==200
    assert client.get("/api/runs").json()["runs"][0]["id"]=="run"
    assert client.get("/api/runs/run/evidence").json()["test_evaluated"] is False
    assert client.get("/api/runs/nonexistent").status_code==404
    assert client.get("/api/runs/run/factors").status_code==422
def test_http_requests(service):
    c=TestClient(create_app(service))
    assert c.post("/api/start",json={"profile_id":"demo"},headers={"origin":"https://evil.test"}).status_code==403
    assert c.post("/api/start",json={"profile_id":"demo","command":"bad"}).status_code==422
    assert c.get("/",headers={"host":"bad.test"}).status_code==400
    assert c.post("/api/start",json={"profile_id":"missing"}).status_code==404
def test_mcp_default_toolset(service):
    import asyncio
    async def run():
        ts=await build_server(service).list_tools()
        assert len(ts)==5 and all(t.annotations.readOnlyHint for t in ts)
        enabled=await build_server(service,True).list_tools()
        assert len(enabled)==7
        start=next(t for t in enabled if t.name=="start_research_workflow")
        assert start.annotations.readOnlyHint is False and start.annotations.destructiveHint is False
    asyncio.run(run())

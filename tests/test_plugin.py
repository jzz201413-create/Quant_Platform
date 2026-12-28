import asyncio
import pytest
from pathlib import Path
from quant_platform.config import Modules
from quant_platform.service import ResearchService
from quant_platform.plugin_app import plugin_profile,dashboard,RESOURCE_URI,MIME_TYPE
from quant_platform.plugin_security import guard_tool
from quant_platform.demo import prepare_demo
from quant_platform.mcp_server import build_server
from quant_platform.util import read_json,write_json,sha256

@pytest.fixture
def service(tmp_path):
    s=ResearchService(tmp_path,Modules(tmp_path/"modules"))
    yield s
    s.executor.shutdown()

def test_plugin_readonly_gate(service):
    async def check():
        server=build_server(service,plugin_dev=True)
        tools=await server.list_tools()
        assert len(tools)==8
        assert all(t.annotations.readOnlyHint for t in tools)
        assert "start_research_workflow" not in {t.name for t in tools}
        resources=await server.list_resources();assert len(resources)==1
        assert str(resources[0].uri)==RESOURCE_URI and resources[0].mimeType==MIME_TYPE
        widget=next(t for t in tools if t.name=="show_research_dashboard")
        assert widget.meta["ui"]["resourceUri"]==RESOURCE_URI
        assert resources[0].meta["ui"]["csp"]=={"connectDomains":[],"resourceDomains":[]}
    asyncio.run(check())

def test_plugin_write_annotations(service):
    async def check():
        server=build_server(service,allow_start=True,allow_ingest=True,plugin_dev=True)
        tool={x.name:x for x in await server.list_tools()}
        assert len(tool)==18
        for k in ["create_dataset","append_dataset_rows","register_cn_research_profile","prepare_synthetic_demo","start_research_workflow"]:
            assert not tool[k].annotations.readOnlyHint and not tool[k].annotations.destructiveHint and not tool[k].annotations.openWorldHint
        assert tool["seal_dataset"].annotations.destructiveHint and tool["seal_dataset"].annotations.idempotentHint
        assert not tool["start_research_workflow"].annotations.idempotentHint
        assert tool["append_dataset_rows"].annotations.idempotentHint
    asyncio.run(check())

def test_demo_source_and_plugin_profile(service):
    res=prepare_demo(service)
    assert res["source_kind"]=="synthetic" and res["bar_rows"]==4800 and res["benchmark_rows"]==400
    cfg=plugin_profile(service,res["profile_id"])
    manifest=Path(cfg["data"]["dataset_export_manifest"])
    doc=read_json(manifest);doc["source_kind"]="public_provider";write_json(manifest,doc)
    with pytest.raises(ValueError,match="provenance mismatch"):plugin_profile(service,res["profile_id"])

def test_unknown_profile_rejected(service):
    with pytest.raises(FileNotFoundError):plugin_profile(service,"other")

def test_guard_redacts_private_path():
    @guard_tool()
    def fn():raise FileNotFoundError("/home/secret/private.csv")
    with pytest.raises(ValueError) as exc:fn()
    assert "/home" not in str(exc.value) and "Unknown" in str(exc.value)

def test_provenance_data_manifest_verified(service):
    r=service.registry; r.create("sample","profile");r.start_stage("sample",0,"data")
    p=service.workspace/"runs/sample/data";p.mkdir(parents=True)
    write_json(p/"manifest.json",{"data_version":"sample","provenance":{"source_kind":"synthetic","snapshot_sha256":"abc","benchmark_sha256":"def"}})
    r.finish_stage("sample","data","COMPLETE","data-artifact",sha256(p/"manifest.json"),"data")
    r.status("sample","RUNNING")
    d=dashboard(service,"sample")
    assert d["provenance"]["source_kind"]=="synthetic" and not d["metrics"]
    (p/"manifest.json").write_text("{}")
    with pytest.raises(ValueError,match="checksum"):dashboard(service,"sample")

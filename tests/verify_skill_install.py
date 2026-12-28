"""Exercise a real local MCP configuration obtained from codex mcp get. No model sign-in."""
import asyncio,json,sys
from pathlib import Path
from mcp import ClientSession,StdioServerParameters
from mcp.client.stdio import stdio_client

async def main():
    cfg=json.loads(Path(sys.argv[1]).read_text())["transport"]
    assert cfg["type"]=="stdio"
    async with stdio_client(StdioServerParameters(command=cfg["command"],args=cfg["args"])) as (read,write):
        async with ClientSession(read,write) as s:
            await s.initialize()
            names={t.name for t in (await s.list_tools()).tools}
            assert {"prepare_synthetic_demo","start_research_workflow","get_backtest_evidence","get_research_provenance"}.issubset(names)
            async def call(name,args=None):
                r=await s.call_tool(name,args or {});assert not r.isError,r.content;return r.structuredContent
            cap=await call("get_research_capabilities");assert cap["research_start_enabled"] and cap["data_writes_enabled"]
            r=await call("prepare_synthetic_demo");assert r["source_kind"]=="synthetic"
            start=await call("start_research_workflow",{"profile_id":r["profile_id"],"request_id":"skill-install-demo-"+r["profile_id"]})
            for _ in range(120):
                status=await call("get_workflow_status",{"run_id":start["run_id"]})
                if status["status"] not in {"QUEUED","RUNNING"}:break
                await asyncio.sleep(1)
            assert status["status"]=="COMPLETE",status
            assert len(status["stages"])==4 and all(x["status"]=="COMPLETE" for x in status["stages"])
            ev=await call("get_backtest_evidence",{"run_id":start["run_id"]})
            assert ev["provenance"]["source_kind"]=="synthetic" and ev["candidate_count"]==256
            print("PASS registered stdio skill backend: 4 stages, 256 historical synthetic candidates, outcome="+ev["status"])
if __name__=="__main__":asyncio.run(main())

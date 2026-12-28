"""Protocol + actual async pipeline integration for local ChatGPT MCP Apps plugin."""
import asyncio, random, math, json, sys
from pathlib import Path
from datetime import date,timedelta
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

async def main():
    async with httpx.AsyncClient(trust_env=False,timeout=90) as client,streamable_http_client("http://127.0.0.1:8770/mcp",http_client=client) as (read,write,_):
        async with ClientSession(read,write) as session:
            await session.initialize()
            names={t.name for t in (await session.list_tools()).tools}
            assert len(names)==18 and "append_dataset_rows" in names and "show_research_dashboard" in names
            resources=await session.list_resources();uri=str(resources.resources[0].uri)
            assert uri=="ui://quant-platform/research-dashboard.html"
            resource=await session.read_resource(uri)
            assert resource.contents[0].mimeType=="text/html;profile=mcp-app" and "ui/initialize" in resource.contents[0].text
            print("PASS UI resource discovery and read",flush=True)
            async def call(tool,kwargs):
                res=await session.call_tool(tool,kwargs)
                assert not res.isError, res
                return res.structuredContent
            missing=await session.call_tool("start_research_workflow",{"profile_id":"unknown"});assert missing.isError and "/workspace/" not in str(missing.content)
            unknown=await session.call_tool("place_trade",{});assert unknown.isError
            cap=await call("get_research_capabilities",{});assert cap["data_writes_enabled"] and cap["research_start_enabled"]
            schema=await call("describe_dataset_schema",{"kind":"daily_ohlcv"});assert "instrument" in schema["row_schema"]["properties"]
            src={"name":"Synthetic protocol integration","kind":"daily_ohlcv","market":"CN","currency":"CNY","timezone":"Asia/Shanghai","source_kind":"synthetic","source_reference":"Deterministic random research harness seed 42","rights_note":"Synthetic test only; not actual observations","as_of":"2025-12-31T00:00:00Z"}
            d=(await call("create_dataset",{"spec":src}))["dataset_id"]
            days=[];day=date(2023,1,3)
            while len(days)<400:
                if day.weekday()<5:days.append(day.isoformat())
                day+=timedelta(days=1)
            rng=random.Random(42);bars=[]
            for i in range(6):
                close=10+i
                for j,day in enumerate(days):
                    old=close;close=old*(1+rng.gauss(.0004,.018))
                    vol=1000000+rng.randint(0,900000)
                    for adjust in ("raw","qfq"):
                        bars.append({"instrument":f"60000{i+1}","trade_date":day,"adjustment":adjust,"open":old,"high":max(old,close)*1.003,"low":min(old,close)*.997,"close":close,"volume":vol,"amount":vol*close,"change_pct":100*(close/old-1)})
            for i in range(0,len(bars),500):await call("append_dataset_rows",{"dataset_id":d,"rows":bars[i:i+500]})
            r=await call("seal_dataset",{"dataset_id":d});assert r["row_count"]==4800
            bad=await session.call_tool("append_dataset_rows",{"dataset_id":d,"rows":bars[:1]});assert bad.isError
            b=(await call("create_dataset",{"spec":{**src,"name":"Synthetic benchmark","kind":"numeric_observations"}}))["dataset_id"]
            obs=[{"entity":"synthetic-benchmark","field":"close","observed_date":day,"available_date":day,"value":100*math.exp(i*.0002),"unit":"index points"} for i,day in enumerate(days)]
            await call("append_dataset_rows",{"dataset_id":b,"rows":obs});await call("seal_dataset",{"dataset_id":b})
            result=await call("register_cn_research_profile",{"dataset_id":d,"profile_id":"synthetic-ingest","segments":{"train":[days[0],days[199]],"valid":[days[200],days[299]],"test":[days[300],days[-1]]},"calendar":days,"benchmark_id":b})
            assert result["instruments"]==6 and result["source_kind"]=="synthetic"
            print("PASS MCP HTTP write path: 4,800 synthetic bars + 400 observations, sealed and registered",flush=True)
            bad=await session.call_tool("start_research_workflow",{"profile_id":"../bad"});assert bad.isError
            run=(await call("start_research_workflow",{"profile_id":"synthetic-ingest"}))["run_id"]
            print("PASS async workflow queued",run,flush=True)
            # Concurrent workflow requests must be blocked while computation runs.
            other=await session.call_tool("start_research_workflow",{"profile_id":"synthetic-ingest"});assert other.isError
            for i in range(100):
                status=await call("get_workflow_status",{"run_id":run})
                if status["status"] not in ["QUEUED","RUNNING"]:break
                await asyncio.sleep(1)
            assert status["status"]=="COMPLETE",status
            prov=await call("get_research_provenance",{"run_id":run});assert prov["source_kind"]=="synthetic"
            report=await call("show_research_dashboard",{"run_id":run})
            assert report["provenance"]["source_kind"]=="synthetic" and report["metrics"]["candidate_count"]==256
            assert report["workflow"]["outcome"] in {"NO_VALIDATION_CANDIDATE","TEST_CRITERIA_FAILED","QUALIFIED"}
            evidence=await call("get_backtest_evidence",{"run_id":run}); assert evidence["provenance"]["source_kind"]=="synthetic"
            factors=await call("get_factor_report",{"run_id":run});models=await call("get_model_comparison",{"run_id":run})
            assert len(models["models"])==8 and factors["factors"]
            allruns=await call("list_research_runs",{});assert len(allruns["runs"])==1
            assert "synthetic-ingest" in (await call("list_research_profiles",{}))["profiles"]
            assert len((await call("list_datasets",{}))["datasets"])==2
            info=await call("get_dataset_info",{"dataset_id":d,"limit":2});assert len(info["sample"])==2
            # Save ONLY synthetic aggregate report for widget harness.
            if len(sys.argv)>1:Path(sys.argv[1]).write_text(json.dumps(report,ensure_ascii=False,indent=2))
            print("PASS async full workflow and dashboard, model/factor/evidence provenance",report["workflow"]["outcome"],flush=True)
            demo=await call("prepare_synthetic_demo",{});assert demo["source_kind"]=="synthetic" and demo["bar_rows"]==4800
            assert len((await call("list_research_runs",{}))["runs"])==1
            assert demo["profile_id"] in (await call("list_research_profiles",{}))["profiles"]
            print("PASS one-call synthetic demo creates a profile without starting computation",flush=True)
if __name__=="__main__":asyncio.run(main())

"""Protocol integration: synthetic-only dataset, not real prices. Start loopback MCP --allow-ingest first."""
import asyncio, random, math
from datetime import date,timedelta
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

async def main():
    async with httpx.AsyncClient(trust_env=False,timeout=90) as client,streamable_http_client("http://127.0.0.1:8771/mcp",http_client=client) as (read,write,_):
        async with ClientSession(read,write) as session:
            await session.initialize()
            names={t.name for t in (await session.list_tools()).tools}
            assert len(names)==12 and "append_dataset_rows" in names
            async def call(tool,kwargs):
                res=await session.call_tool(tool,kwargs)
                assert not res.isError, res
                return res.structuredContent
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
            print("PASS MCP HTTP write path: 4,800 labeled synthetic bars + 400 observations, sealed and registered",result)
if __name__=="__main__":asyncio.run(main())

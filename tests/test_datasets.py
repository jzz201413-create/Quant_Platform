import pytest
from pathlib import Path
from quant_platform.datasets import DatasetStore,materialize_cn_profile,MAX_BATCH
from quant_platform.config import get_profile,Modules
from quant_platform.workflow import input_inventory
from quant_platform.service import ResearchService
from quant_platform.mcp_server import build_server
from quant_platform.util import read_json,write_json

def spec(kind="daily_ohlcv",market="CN"):
    return {"name":"sample","kind":kind,"market":market,"currency":"CNY" if market=="CN" else "USD","timezone":"Asia/Shanghai" if market=="CN" else "America/New_York","source_kind":"synthetic","source_reference":"unit test fixture","rights_note":"generated for testing only","as_of":"2025-01-01T00:00:00Z"}
def bar(ticker="600001",day="2024-01-02",adj="raw",price=10.):
    return {"instrument":ticker,"trade_date":day,"adjustment":adj,"open":price,"high":price+1,"low":price-1,"close":price,"volume":10000,"amount":100000,"change_pct":0}
def obs(day="2024-01-02",field="close",value=100):
    return {"entity":"benchmark","field":field,"observed_date":day,"available_date":day,"value":value,"unit":"index points"}

@pytest.fixture
def store(tmp_path):return DatasetStore(tmp_path)
def test_ingest_idempotency_and_seal(store):
    d=store.create(spec())["dataset_id"]
    assert store.append(d,[bar()])["added_rows"]==1
    assert store.append(d,[bar()])["added_rows"]==0
    result=store.seal(d);assert result["state"]=="SEALED" and len(result["snapshot_sha256"])==64
    assert store.seal(d)==result
    with pytest.raises(ValueError):store.append(d,[bar(day="2024-01-03")])
    assert store.inspect(d)["sample"][0]["close"]==10
def test_conflicting_batch_atomic(store):
    d=store.create(spec())["dataset_id"];store.append(d,[bar()])
    with pytest.raises(ValueError):store.append(d,[bar(day="2024-01-03"),bar(price=12)])
    assert store.inspect(d)["row_count"]==1
def test_bad_bar(store):
    d=store.create(spec())["dataset_id"]
    for row in [{**bar(),"high":1},{**bar(),"close":float("nan")},{**bar(),"volume":-1},{**bar(),"volume":True},{**bar(),"instrument":"../escape"},{**bar(),"unknown":4},{**bar(),"trade_date":"2025-02-01"}]:
        with pytest.raises(ValueError):store.append(d,[row])
    assert store.inspect(d)["row_count"]==0
def test_observation_pit(store):
    d=store.create(spec("numeric_observations"))["dataset_id"]
    with pytest.raises(ValueError):store.append(d,[{**obs(),"available_date":"2023-01-01"}])
    row={**obs(),"available_date":"2024-02-02"};store.append(d,[row]);store.seal(d)
    assert store.inspect(d)["sample"][0]["available_date"]=="2024-02-02"
def test_snapshot_tampering(store):
    d=store.create(spec())["dataset_id"];store.append(d,[bar()]);store.seal(d)
    p=store.path(d);obj=read_json(p);obj["rows"][0]["close"]=11;write_json(p,obj)
    with pytest.raises(ValueError):store.inspect(d)
def test_limits_and_empty(store):
    d=store.create(spec())["dataset_id"]
    with pytest.raises(ValueError):store.seal(d)
    with pytest.raises(ValueError):store.append(d,[bar()]*(MAX_BATCH+1))
    with pytest.raises(ValueError):store.inspect(d,21)
    with pytest.raises(ValueError):store.inspect("../run")
def test_invalid_metadata(store):
    for update in [{"source_reference":""},{"timezone":"Fake/zone"},{"as_of":"2024-01-01T00:00:00"},{"source_kind":"unknown"}]:
        with pytest.raises(ValueError):store.create({**spec(),**update})
def test_cn_profile_bridge(store,tmp_path):
    d=store.create(spec())["dataset_id"];days=["2024-01-02","2024-01-03","2024-01-04"]
    store.append(d,[bar(f"60000{i}",day,adj) for i in range(1,6) for day in days for adj in ["raw","qfq"]]);store.seal(d)
    b=store.create(spec("numeric_observations"))["dataset_id"];store.append(b,[obs(day) for day in days]);store.seal(b)
    segments=dict(zip(["train","valid","test"],[[x,x] for x in days]))
    result=materialize_cn_profile(store,tmp_path,d,"profile",segments,days,b)
    assert result["instruments"]==5
    cfg=get_profile(tmp_path,"profile");inventory=input_inventory(cfg["data"])
    assert len(inventory["raw"])==5 and inventory["dataset_export_manifest"]
    with pytest.raises(FileExistsError):materialize_cn_profile(store,tmp_path,d,"profile",segments,days,b)
    file=Path(cfg["data"]["raw_dir"])/"600001.parquet";file.write_bytes(b"tampered")
    with pytest.raises(ValueError):input_inventory(cfg["data"])
def test_other_market_stored_not_backtested(store,tmp_path):
    d=store.create(spec(market="US"))["dataset_id"];store.append(d,[bar("AAPL")]);store.seal(d)
    assert store.inspect(d)["sample"][0]["instrument"]=="AAPL"
    with pytest.raises(ValueError,match="Current engine accepts only CN"):
        materialize_cn_profile(store,tmp_path,d,"bad",{},[],None)
def test_ingest_tool_opt_in(tmp_path):
    import asyncio
    s=ResearchService(tmp_path,Modules(tmp_path/"modules"))
    async def run():
        default=await build_server(s).list_tools()
        enabled=await build_server(s,allow_ingest=True).list_tools()
        assert len(default)==5 and len(enabled)==12
        tools={x.name:x for x in enabled}
        assert tools["get_dataset_info"].annotations.readOnlyHint
        assert not tools["append_dataset_rows"].annotations.readOnlyHint
        assert tools["append_dataset_rows"].annotations.idempotentHint
        assert not tools["register_cn_research_profile"].annotations.destructiveHint
    asyncio.run(run());s.executor.shutdown()

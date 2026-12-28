from pathlib import Path
import pytest
from quant_platform.config import Modules,get_profile
from quant_platform.service import ResearchService
from quant_platform.util import stable_hash,read_json
from quant_platform.datasets import DatasetStore,materialize_cn_profile
from test_datasets import spec,bar,obs

def test_retry_returns_completed_existing_run(tmp_path):
    from quant_platform.demo import prepare_demo
    s=ResearchService(tmp_path,Modules(tmp_path/"modules"))
    d=prepare_demo(s);profile=d["profile_id"];run=stable_hash({"workflow_request":"same-request"})[:32]
    s.registry.create(run,profile);s.registry.status(run,"COMPLETE","TEST_CRITERIA_FAILED")
    r=s.start(profile,"same-request")
    assert r=={"run_id":run,"profile_id":profile,"status":"COMPLETE","reused":True}
    assert len(s.registry.list())==1
    s.executor.shutdown()

def test_quarterly_fundamental_bridge_and_duplicate_alias(tmp_path):
    from quant_platform.workflow import input_inventory
    store=DatasetStore(tmp_path);days=["2024-01-02","2024-01-03","2024-01-04"]
    d=store.create(spec())["dataset_id"];store.append(d,[bar(f"60000{i}",day,adj) for i in range(1,6) for day in days for adj in ["raw","qfq"]]);store.seal(d)
    b=store.create(spec("numeric_observations"))["dataset_id"];store.append(b,[obs(day) for day in days]);store.seal(b)
    f=store.create(spec("numeric_observations"))["dataset_id"];rows=[{"entity":f"SH60000{i}","field":"fund_roe_ttm","observed_date":"2023-09-30","available_date":"2023-10-31","value":i/100,"unit":"ratio"} for i in range(1,6)]
    store.append(f,rows);store.seal(f)
    segments=dict(zip(["train","valid","test"],[[day,day] for day in days]))
    result=materialize_cn_profile(store,tmp_path,d,"with-pit",segments,days,b,f)
    assert result["fundamental_fields"]==["fund_roe_ttm_q"]
    cfg=get_profile(tmp_path,"with-pit")
    inv=input_inventory(cfg["data"]);assert len(inv["pit_events"])==5
    manifest=read_json(Path(cfg["data"]["dataset_export_manifest"]));assert manifest["fundamental_id"]==f
    g=store.create(spec("numeric_observations"))["dataset_id"];store.append(g,rows+[{**rows[0],"entity":"600001","value":0.99}]);store.seal(g)
    with pytest.raises(ValueError,match="Duplicate normalized"):materialize_cn_profile(store,tmp_path,d,"duplicate",segments,days,b,g)

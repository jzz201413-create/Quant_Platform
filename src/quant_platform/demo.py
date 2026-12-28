"""Deterministic, explicitly synthetic data; never use as real market evidence."""
from datetime import date,timedelta
from math import exp
from random import Random
from uuid import uuid4
from .datasets import DatasetStore,materialize_cn_profile,MAX_BATCH

def prepare_demo(service):
    # Every call is an additive demo with distinct IDs; no existing dataset is overwritten.
    store=DatasetStore(service.workspace)
    spec={"name":"SYNTHETIC demo only","kind":"daily_ohlcv","market":"CN","currency":"CNY","timezone":"Asia/Shanghai",
          "source_kind":"synthetic","source_reference":"Deterministic synthetic test fixture, seed 42; no real securities or prices represented",
          "rights_note":"Generated synthetic records for software research demonstration only","as_of":"2025-12-31T00:00:00Z"}
    days=[];day=date(2023,1,3)
    while len(days)<400:
        if day.weekday()<5:days.append(day.isoformat())
        day+=timedelta(days=1)
    d=store.create(spec)["dataset_id"];rng=Random(42);bars=[]
    for i in range(6):
        close=10+i
        for day in days:
            old=close;close=old*(1+rng.gauss(.0004,.018));vol=1_000_000+rng.randint(0,900_000)
            for adj in ("raw","qfq"):
                bars.append({"instrument":f"60000{i+1}","trade_date":day,"adjustment":adj,"open":old,"high":max(old,close)*1.003,
                    "low":min(old,close)*.997,"close":close,"volume":vol,"amount":vol*close,"change_pct":100*(close/old-1)})
    for i in range(0,len(bars),MAX_BATCH):store.append(d,bars[i:i+MAX_BATCH])
    snapshot=store.seal(d)
    b=store.create({**spec,"name":"SYNTHETIC benchmark only","kind":"numeric_observations"})["dataset_id"]
    store.append(b,[{"entity":"synthetic-index","field":"close","observed_date":day,"available_date":day,
                    "value":100*exp(i*.0002),"unit":"synthetic index points"} for i,day in enumerate(days)])
    store.seal(b)
    profile="synthetic-demo-"+uuid4().hex[:12]
    res=materialize_cn_profile(store,service.workspace,d,profile,{"train":[days[0],days[199]],"valid":[days[200],days[299]],"test":[days[300],days[-1]]},days,b)
    return {**res,"bar_rows":snapshot["row_count"],"benchmark_rows":len(days),"warning":"SYNTHETIC demonstration data only, not actual market data. No workflow started yet."}

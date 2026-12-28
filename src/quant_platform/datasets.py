"""Bounded, versioned local AI data ingestion. Data is never inferred or downloaded here."""
from collections import defaultdict
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from uuid import uuid4
import fcntl
import calendar as cal
import re
import shutil
from typing import Literal
from zoneinfo import ZoneInfo
from pydantic import BaseModel, ConfigDict, Field, model_validator, field_validator
from .config import normalize_profile,validate_name
from .util import now,read_json,write_json,stable_hash,tree_inventory

MAX_DATASETS=100
MAX_ROWS=100_000
MAX_BATCH=500
MAX_SAMPLE=20
SAFE_SYMBOL=re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}\Z")

class Strict(BaseModel):
    model_config=ConfigDict(extra="forbid",str_strip_whitespace=True,allow_inf_nan=False)

class DatasetSpec(Strict):
    name: str=Field(min_length=1,max_length=100)
    kind: Literal["daily_ohlcv","numeric_observations"]
    market: str=Field(min_length=1,max_length=32,pattern=r"^[A-Za-z0-9_-]+$")
    currency: str=Field(min_length=1,max_length=12,pattern=r"^[A-Za-z0-9_-]+$")
    timezone: str=Field(min_length=1,max_length=80)
    source_kind: Literal["user_provided","public_provider","licensed_provider","synthetic"]
    source_reference: str=Field(min_length=1,max_length=500,description="Provider, citation or user-supplied file description, not an executable URL.")
    rights_note: str=Field(min_length=1,max_length=500,description="User-declared permitted research use; source and redistribution rights are not independently verified.")
    as_of: datetime
    @field_validator("timezone")
    @classmethod
    def valid_zone(cls,value):
        try:ZoneInfo(value)
        except Exception:raise ValueError("Unknown IANA timezone")
        return value
    @field_validator("as_of")
    @classmethod
    def timestamp_has_zone(cls,value):
        if value.utcoffset() is None:raise ValueError("as_of needs timezone")
        if value > datetime.now(value.tzinfo):raise ValueError("Future source snapshot")
        return value

class DailyBar(Strict):
    instrument: str=Field(min_length=1,max_length=64)
    trade_date: date
    adjustment: Literal["raw","qfq","hfq","adjusted"]
    open: float=Field(gt=0)
    high: float=Field(gt=0)
    low: float=Field(gt=0)
    close: float=Field(gt=0)
    volume: float=Field(ge=0)
    amount: float|None=Field(default=None,ge=0)
    change_pct: float|None=None
    turnover: float|None=Field(default=None,ge=0)
    @field_validator("open","high","low","close","volume","amount","change_pct","turnover",mode="before")
    @classmethod
    def numeric_not_bool(cls,value):
        if isinstance(value,bool):raise ValueError("Boolean not a numeric observation")
        return value
    @model_validator(mode="after")
    def valid_bar(self):
        if not SAFE_SYMBOL.fullmatch(self.instrument) or ".." in self.instrument:raise ValueError("Invalid instrument")
        if not self.low<=min(self.open,self.close)<=max(self.open,self.close)<=self.high:raise ValueError("Invalid OHLC range")
        return self

class Observation(Strict):
    entity: str=Field(min_length=1,max_length=64,pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$")
    field: str=Field(min_length=1,max_length=80,pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$")
    observed_date: date
    available_date: date
    value: float
    unit: str=Field(min_length=1,max_length=40)
    @field_validator("value",mode="before")
    @classmethod
    def numeric_not_bool(cls,value):
        if isinstance(value,bool):raise ValueError("Boolean not a numeric observation")
        return value
    @model_validator(mode="after")
    def availability(self):
        if self.available_date<self.observed_date:raise ValueError("Available date precedes observation date")
        return self

def _key(kind,row):
    if kind=="daily_ohlcv":return (row["instrument"],row["trade_date"],row["adjustment"])
    return (row["entity"],row["field"],row["observed_date"],row["available_date"])

def _summary(doc):
    return {**{k:doc[k] for k in ("dataset_id","spec","state","created_at","snapshot_sha256")}, "row_count":len(doc["rows"]),
            "source_verification":"USER_DECLARED_UNVERIFIED",
            "warning":"Synthetic data is for functional tests only." if doc["spec"]["source_kind"]=="synthetic" else "Structure checked; underlying source authenticity, historical revisions and redistribution rights are not independently verified."}

def _snapshot(doc):
    return stable_hash({"schema_version":1,"spec":doc["spec"],"rows":sorted(doc["rows"],key=lambda r:_key(doc["spec"]["kind"],r))})

class DatasetStore:
    def __init__(self,workspace):
        self.root=Path(workspace).resolve()/"datasets"
        self.root.mkdir(parents=True,exist_ok=True)
        if self.root.is_symlink():raise ValueError("Dataset directory cannot be a symlink")

    @contextmanager
    def lock(self):
        with (self.root/".lock").open("a") as f:
            fcntl.flock(f,fcntl.LOCK_EX)
            try:yield
            finally:fcntl.flock(f,fcntl.LOCK_UN)

    def path(self,dataset_id):
        if not isinstance(dataset_id,str) or not re.fullmatch(r"[0-9a-f]{32}",dataset_id):raise ValueError("Invalid dataset ID")
        p=self.root/(dataset_id+".json")
        if p.is_symlink():raise ValueError("Dataset file cannot be a symlink")
        return p

    def _read(self,dataset_id):
        p=self.path(dataset_id)
        if not p.is_file():raise KeyError("Unknown dataset")
        doc=read_json(p)
        if doc["dataset_id"]!=dataset_id:raise ValueError("Dataset ID mismatch")
        if doc["state"]=="SEALED" and doc["snapshot_sha256"]!=_snapshot(doc):raise ValueError("Dataset snapshot checksum mismatch")
        return doc

    def create(self,spec):
        spec=DatasetSpec.model_validate(spec).model_dump(mode="json")
        with self.lock():
            if len(list(self.root.glob("*.json")))>=MAX_DATASETS:raise ValueError("Workspace dataset quota exceeded")
            dataset_id=uuid4().hex
            doc={"dataset_id":dataset_id,"spec":spec,"state":"DRAFT","created_at":now(),"snapshot_sha256":None,"rows":[]}
            write_json(self.path(dataset_id),doc)
            return _summary(doc)

    def append(self,dataset_id,rows):
        if not isinstance(rows,list) or not 1<=len(rows)<=MAX_BATCH:raise ValueError("Batch must contain 1–500 rows")
        with self.lock():
            doc=self._read(dataset_id)
            if doc["state"]!="DRAFT":raise ValueError("Sealed dataset is immutable")
            kind=doc["spec"]["kind"];schema=DailyBar if kind=="daily_ohlcv" else Observation
            max_date=datetime.fromisoformat(doc["spec"]["as_of"]).astimezone(ZoneInfo(doc["spec"]["timezone"])).date()
            known={_key(kind,r):r for r in doc["rows"]}
            added=0
            for r in rows:
                row=schema.model_validate(r).model_dump(mode="json")
                observed=row["trade_date"] if kind=="daily_ohlcv" else row["available_date"]
                if date.fromisoformat(observed)>max_date:raise ValueError("Row available after source as_of")
                key=_key(kind,row)
                if key in known:
                    if known[key]!=row:raise ValueError("Conflicting duplicate row; batch was not committed")
                    continue
                known[key]=row;added+=1
            if len(known)>MAX_ROWS:raise ValueError("Dataset row quota exceeded")
            doc["rows"]=list(known.values());write_json(self.path(dataset_id),doc)
            return {**_summary(doc),"added_rows":added}

    def seal(self,dataset_id):
        with self.lock():
            doc=self._read(dataset_id)
            if doc["state"]=="SEALED":return _summary(doc)
            if not doc["rows"]:raise ValueError("Cannot seal an empty dataset")
            doc["rows"].sort(key=lambda r:_key(doc["spec"]["kind"],r))
            doc["snapshot_sha256"]=_snapshot(doc);doc["state"]="SEALED";write_json(self.path(dataset_id),doc)
            return _summary(doc)

    def list(self):
        with self.lock():
            return [_summary(self._read(p.stem)) for p in sorted(self.root.glob("*.json"))]

    def inspect(self,dataset_id,limit=5):
        with self.lock():
            doc=self._read(dataset_id)
            if type(limit) is not int or not 0<=limit<=MAX_SAMPLE:raise ValueError("Preview limit must be 0–20")
            return {**_summary(doc),"sample":doc["rows"][:limit]}

    def sealed(self,dataset_id):
        with self.lock():
            doc=self._read(dataset_id)
            if doc["state"]!="SEALED":raise ValueError("Seal dataset before research")
            return doc

def materialize_cn_profile(store,workspace,dataset_id,profile_id,segments,calendar,benchmark_id=None,fundamental_id=None):
    """Explicit A-share adapter; never silently run US/crypto data through A-share rules."""
    import pandas as pd
    workspace=Path(workspace).resolve();profile_id=validate_name(profile_id)
    doc=store.sealed(dataset_id);spec=doc["spec"]
    if spec["kind"]!="daily_ohlcv" or spec["market"]!="CN" or spec["currency"]!="CNY" or spec["timezone"]!="Asia/Shanghai":
        raise ValueError("Current engine accepts only CN/CNY/Asia/Shanghai daily bars; other datasets may be stored but not backtested")
    if not isinstance(calendar,list) or not 1<=len(calendar)<=5500:raise ValueError("Provide a bounded authoritative exchange trading calendar")
    days=[date.fromisoformat(d).isoformat() for d in calendar]
    if days!=sorted(set(days)):raise ValueError("Calendar must be sorted and unique")
    dayset=set(days); groups=defaultdict(list)
    for row in doc["rows"]:
        ticker=row["instrument"]
        if not re.fullmatch(r"[036][0-9]{5}",ticker):raise ValueError("Only explicit Shanghai/Shenzhen 6-digit symbols are supported by this adapter")
        if row["adjustment"] not in {"raw","qfq"}:raise ValueError("Both raw and qfq required; no inferred adjustment")
        if row["trade_date"] not in dayset:raise ValueError("Bar is outside supplied calendar")
        if row["adjustment"]=="raw" and (row["amount"] is None or row["change_pct"] is None):
            raise ValueError("Realistic A-share execution requires vendor-supplied amount and change_pct on raw rows")
        groups[(ticker,row["adjustment"])].append(row)
    tickers=sorted({a for a,_ in groups})
    if len(tickers)<5 or any((t,a) not in groups for t in tickers for a in ("raw","qfq")):
        raise ValueError("At least five instruments with raw and qfq are required")
    bench=None
    if benchmark_id:
        b=store.sealed(benchmark_id)
        if b["spec"]["kind"]!="numeric_observations" or b["spec"]["market"]!="CN" or b["spec"]["currency"]!="CNY":raise ValueError("Benchmark must be a CN/CNY numeric observations dataset")
        if (b["spec"]["source_kind"]=="synthetic")!=(spec["source_kind"]=="synthetic"):raise ValueError("Do not mix synthetic and non-synthetic data")
        rows=b["rows"]
        if len({r["entity"] for r in rows})!=1 or any(r["field"]!="close" or r["value"]<=0 or r["available_date"]!=r["observed_date"] for r in rows):raise ValueError("Benchmark must be one positive closing-price series, available on observation date")
        if len(rows)!=len({r["observed_date"] for r in rows}):raise ValueError("Benchmark dates must be unique")
        if not dayset.issubset({r["observed_date"] for r in rows}):raise ValueError("Benchmark must cover supplied calendar")
        bench=pd.DataFrame([{"trade_date":r["observed_date"],"close":r["value"]} for r in rows if r["observed_date"] in dayset])
    else:raise ValueError("An explicit benchmark snapshot is required; no synthetic benchmark is inferred")
    pit_by_symbol=defaultdict(list);fundamental_fields=[];fund=None
    if fundamental_id:
        fund=store.sealed(fundamental_id);fs=fund["spec"]
        if fs["kind"]!="numeric_observations" or fs["market"]!="CN" or fs["currency"]!="CNY" or fs["timezone"]!="Asia/Shanghai":
            raise ValueError("Fundamentals must use CN/CNY/Asia/Shanghai numeric observations")
        if (fs["source_kind"]=="synthetic")!=(spec["source_kind"]=="synthetic"):
            raise ValueError("Do not mix synthetic and non-synthetic data")
        units={};fields=set();normalized_keys=set()
        for r in fund["rows"]:
            entity=r["entity"].upper()
            ticker=entity[2:] if entity.startswith(("SH","SZ")) else entity
            expected=("SH" if ticker.startswith("6") else "SZ")+ticker
            if ticker not in tickers or entity not in {ticker,expected}:raise ValueError("Fundamental entity is outside the declared market universe")
            field=r["field"]
            if not re.fullmatch(r"fund_[a-z0-9_]{1,58}",field):raise ValueError("Use explicit quarterly fund_ fields")
            if field in units and units[field]!=r["unit"]:raise ValueError("Fundamental field unit mismatch")
            units[field]=r["unit"];fields.add(field)
            observed=date.fromisoformat(r["observed_date"]);available=date.fromisoformat(r["available_date"])
            if observed.month not in (3,6,9,12) or observed.day!=cal.monthrange(observed.year,observed.month)[1]:raise ValueError("Fundamental period must be quarter end")
            if available<=observed:raise ValueError("Quarterly financial reports must have explicit post-period availability")
            key=(expected,field,observed,available)
            if key in normalized_keys:raise ValueError("Duplicate normalized fundamental event")
            normalized_keys.add(key)
            pit_by_symbol[expected].append({"instrument":expected,"date":available.isoformat(),"period":observed.year*100+observed.month//3,"field":field,"value":r["value"],"report_period":observed.isoformat()})
        if not 1<=len(fields)<=20:raise ValueError("Fundamental field limit is 1–20")
        # Qlib PIT readers expect every requested instrument/field to exist. Reject missing coverage rather than invent values.
        for ticker in tickers:
            instrument=("SH" if ticker.startswith("6") else "SZ")+ticker
            if set(row["field"] for row in pit_by_symbol[instrument])!=fields:raise ValueError("Missing fundamental field or instrument; supply explicit observations")
        fundamental_fields=sorted(f+"_q" for f in fields)
    profile=workspace/"profiles"/f"{profile_id}.json"
    root=workspace/"dataset_exports"/profile_id
    with store.lock():
        if root.exists() or profile.exists():raise FileExistsError("Profile already exists; choose a new name")
        root.mkdir(parents=True,exist_ok=False)
        try:
            for adj in ("raw","qfq"):(root/adj).mkdir()
            for (ticker,adj),rs in sorted(groups.items()):
                frame=pd.DataFrame(rs).rename(columns={"instrument":"symbol","adjustment":"adjust"})
                frame["trade_date"]=pd.to_datetime(frame["trade_date"])
                frame["amount"]=frame["amount"].astype(float);frame["change_pct"]=frame["change_pct"].astype(float);frame["turnover"]=frame["turnover"].astype(float)
                frame.sort_values("trade_date").to_parquet(root/adj/(ticker+".parquet"),index=False)
            (root/"calendar.txt").write_text("\n".join(days)+"\n");bench.sort_values("trade_date").to_csv(root/"benchmark.csv",index=False)
            cfg={"schema_version":1,"data":{"raw_dir":str(root/"raw"),"qfq_dir":str(root/"qfq"),"calendar":str(root/"calendar.txt"),"benchmark":str(root/"benchmark.csv"),"dataset_export_manifest":str(root/"export_manifest.json"),"data_version":doc["snapshot_sha256"],"source_note":f"AI-ingested {spec['source_kind']} dataset; user-declared unverified provenance; benchmark {benchmark_id}; calendar supplied by caller."},"segments":segments,
                 "factor":{"alpha158":False,"windows":[5,20],"min_assets":5,"min_days":20,"top_k":12,"kernels":1},"model":{"threads":1,"seed":42},
                 "strategy":{"min_cross_section":5,"top_ks":[2,3],"rebalance_intervals":[5,10],"weightings":["equal","rank"],"buffers":[0,1],"max_weight":0.5,"min_scores":[None,0.0],"criteria":{"require_benchmark_excess":True},"sample_note":"Functional test only if synthetic; historical data provenance and constituent history remain unverified."}}
            if fundamental_id:
                (root/"fundamental_events").mkdir()
                for inst,rows in sorted(pit_by_symbol.items()):
                    pd.DataFrame(rows).sort_values(["field","date","period"]).to_csv(root/"fundamental_events"/(inst+".csv"),index=False)
                cfg["data"]["fundamental_events_csv"]=str(root/"fundamental_events")
                cfg["factor"]["fundamental_fields"]=fundamental_fields
                cfg["factor"]["min_coverage"]=0.15
            write_json(root/"export_manifest.json",{"dataset_id":dataset_id,"snapshot_sha256":doc["snapshot_sha256"],"benchmark_id":benchmark_id,"benchmark_sha256":b["snapshot_sha256"],"source_kind":spec["source_kind"],"benchmark_source_kind":b["spec"]["source_kind"],**({"fundamental_id":fundamental_id,"fundamental_sha256":fund["snapshot_sha256"],"fundamental_source_kind":fund["spec"]["source_kind"]} if fundamental_id else {}),"files":tree_inventory(root)})
            cfg=normalize_profile(cfg,root)
            write_json(profile,cfg)
        except Exception:
            shutil.rmtree(root);raise
    return {"profile_id":profile_id,"dataset_id":dataset_id,"snapshot_sha256":doc["snapshot_sha256"],"benchmark_id":benchmark_id,"instruments":len(tickers),"fundamental_id":fundamental_id,"fundamental_fields":fundamental_fields,"status":"REGISTERED","source_kind":spec["source_kind"],"warning":"A-share engine only; synthetic data must not be used to estimate live returns."}

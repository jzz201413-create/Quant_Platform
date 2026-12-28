"""Allowlisted profile schema; the AI never supplies arbitrary subprocess commands."""
from pathlib import Path
from dataclasses import dataclass
import re
from .util import read_json,write_json

NAME=re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}\Z")
MODULE_NAMES=("Quant_Data","Quant_Factor","Quant_Strategy")
EXPECTED={"Quant_Data":"6b20042273e5ef680003926c240559cdbd9cd697",
          "Quant_Factor":"bdd6ddf798b19102263b4fc462bb6dda7401af49",
          "Quant_Strategy":"7899e610d868633de14fcb69f0790edaf7294cc2"}
FACTOR_KEYS={"instruments","region","alpha158","windows","fundamental_fields","entry_lag","holding_days",
             "min_assets","min_days","min_coverage","max_correlation","top_k","kernels"}
MODEL_KEYS={"models","seed","threads","min_assets","params"}
STRATEGY_KEYS={"initial_capital","min_cross_section","models","top_ks","rebalance_intervals","weightings",
               "buffers","max_weight","min_scores","costs","criteria","max_candidates","sample_note"}
DATA_KEYS={"raw_dir","qfq_dir","calendar","benchmark","fundamental_events_csv","data_version","source_note","dataset_export_manifest"}

def validate_name(name):
    if not isinstance(name,str) or not NAME.fullmatch(name) or ".." in name:
        raise ValueError("Invalid workflow/profile identifier")
    return name

def section(raw,key,keys):
    value=raw.get(key,{})
    if not isinstance(value,dict) or set(value)-keys:
        raise ValueError(f"Unsupported options in {key}: {set(value)-keys if isinstance(value,dict) else 'not an object'}")
    return dict(value)

def normalize_profile(raw,base):
    if not isinstance(raw,dict) or set(raw)-{"schema_version","data","segments","factor","model","strategy"}:
        raise ValueError("Unknown profile options")
    if raw.get("schema_version")!=1:raise ValueError("schema_version must be 1")
    data=section(raw,"data",DATA_KEYS); factor=section(raw,"factor",FACTOR_KEYS)
    model=section(raw,"model",MODEL_KEYS); strategy=section(raw,"strategy",STRATEGY_KEYS)
    for k in ("raw_dir","qfq_dir","calendar","benchmark","fundamental_events_csv","dataset_export_manifest"):
        v=data.get(k)
        if not v:
            if k in {"raw_dir","qfq_dir"}:raise ValueError(f"{k} required")
            data[k]=None;continue
        p=Path(v).expanduser()
        p=(base/p).resolve() if not p.is_absolute() else p.resolve()
        if k in {"raw_dir","qfq_dir","fundamental_events_csv"} and not p.is_dir():raise FileNotFoundError(p)
        if k in {"calendar","benchmark","dataset_export_manifest"} and not p.is_file():raise FileNotFoundError(p)
        data[k]=str(p)
    if not isinstance(data.get("data_version"),str) or not data["data_version"].strip():
        raise ValueError("data_version is required")
    segments=raw.get("segments")
    if not isinstance(segments,dict) or set(segments)!={"train","valid","test"}:raise ValueError("Need three chronological segments")
    from datetime import date
    last=None
    for key in ("train","valid","test"):
        pair=segments[key]
        if not isinstance(pair,(list,tuple)) or len(pair)!=2:raise ValueError("Need start,end")
        a,b=map(date.fromisoformat,pair)
        if a>b or (last is not None and a<=last):raise ValueError("Segments must be ordered and nonoverlapping")
        last=b
    if factor.get("entry_lag",1)!=1 or factor.get("holding_days",1)!=1:
        raise ValueError("This integration uses T+1 close execution and one-session model labels")
    if factor.get("fundamental_fields") and not data.get("fundamental_events_csv"):
        raise ValueError("Fundamental fields require a user-supplied PIT event CSV directory")
    if model.get("models") and (not isinstance(model["models"],list) or any(not isinstance(x,str) or not re.fullmatch(r"[a-z_]+",x) for x in model["models"])):
        raise ValueError("Model names must be a bounded list")
    if not 1<=int(model.get("threads",1))<=16 or not 1<=int(factor.get("kernels",1))<=16:raise ValueError("Worker count must be 1–16")
    if strategy.get("max_candidates",1024)>2048:raise ValueError("Maximum 2048 candidates per workflow")
    return {"schema_version":1,"data":data,"segments":segments,"factor":factor,"model":model,"strategy":strategy}

@dataclass(frozen=True)
class Modules:
    root:Path
    def repo(self,name):return self.root/name
    def app(self,name):return self.repo(name)/"Quant_Data" if name=="Quant_Data" else self.repo(name)
    def python(self,name):
        p=self.app(name)/".venv/bin/python"
        if not p.is_file():raise FileNotFoundError(f"Missing component environment: {name}; run bootstrap")
        return p

def register_profile(workspace,name,file):
    name=validate_name(name); file=Path(file).resolve()
    profile=normalize_profile(read_json(file),file.parent)
    dest=Path(workspace)/"profiles"/f"{name}.json"
    if dest.exists():raise FileExistsError("Profile exists; choose a new identifier")
    write_json(dest,profile)
    return dest

def get_profile(workspace,name):
    path=Path(workspace)/"profiles"/f"{validate_name(name)}.json"
    if path.is_symlink():raise ValueError("Profile cannot be a symlink")
    return normalize_profile(read_json(path),path.parent)

"""Deterministic local orchestration. Each component runs in its own venv."""
from pathlib import Path
import json
import os
import subprocess
from uuid import uuid4
import fcntl
from contextlib import contextmanager
from .config import Modules,EXPECTED,validate_name,get_profile
from .registry import Registry
from .util import sha256,stable_hash,write_json,read_json,file_inventory,tree_inventory,checked_manifest,now

REPO_ROOT=Path(__file__).resolve().parents[2]

# Integrated components are editable source in this single repository. Hash actual files
# instead of requiring independent Git checkouts; a run freezes the actual code versions.
IGNORE_COMPONENT_DIRS={".git",".venv","venv","__pycache__",".pytest_cache",".mypy_cache",".ruff_cache","target","build","dist","mlruns",".mlruns","runs","data","Data","Database","database","outputs","output","exports","Exports","private_data","fundamental_pilot","Qlib_Data_Info","qlib_data"}
IGNORE_COMPONENT_SUFFIXES={".pyc",".pyo",".parquet",".duckdb",".db",".sqlite",".sqlite3",".log",".bin"}

def component_source_inventory(repo):
    repo=Path(repo).resolve();files={}
    for current,dirs,names in os.walk(repo,followlinks=False):
        base=Path(current)
        dirs[:]=sorted(d for d in dirs if d not in IGNORE_COMPONENT_DIRS and not d.endswith(".egg-info") and not (base/d).is_symlink())
        for name in sorted(names):
            path=base/name
            if name==".env" or name.startswith(".env.") and name!=".env.example" or name in {"config.local.json","config.local.toml"} or path.suffix in IGNORE_COMPONENT_SUFFIXES:
                continue
            if path.is_file() and not path.is_symlink():files[path.relative_to(repo).as_posix()]=sha256(path)
    if not files:raise ValueError("No component source files")
    return files

def component_revisions(modules):
    out={}
    for name,expected in EXPECTED.items():
        repo=modules.repo(name)
        if not repo.is_dir():raise ValueError(f"Component {name} source missing")
        modules.python(name)
        out[name]={"upstream_base":expected,"source_sha256":stable_hash(component_source_inventory(repo))}
    return out

def input_inventory(data):
    result={"raw":file_inventory(data["raw_dir"],"*.parquet"),"qfq":file_inventory(data["qfq_dir"],"*.parquet")}
    if set(result["raw"])!=set(result["qfq"]):
        raise ValueError("Raw and QFQ instrument filenames must match")
    if data.get("fundamental_events_csv"):result["pit_events"]=file_inventory(data["fundamental_events_csv"],"*.csv")
    for key in ("calendar","benchmark"):
        if data.get(key):result[key]=sha256(data[key])
    if data.get("dataset_export_manifest"):
        path=Path(data["dataset_export_manifest"])
        manifest=read_json(path)
        if manifest["snapshot_sha256"]!=data["data_version"]:raise ValueError("Dataset snapshot mismatch")
        expected={**{"raw/"+k:v for k,v in result["raw"].items()},**{"qfq/"+k:v for k,v in result["qfq"].items()}, "calendar.txt":result.get("calendar"),"benchmark.csv":result.get("benchmark")}
        if "pit_events" in result:expected.update({"fundamental_events/"+k:v for k,v in result["pit_events"].items()})
        if manifest["files"]!=expected:raise ValueError("Dataset export checksum mismatch")
        result["dataset_export_manifest"]=sha256(path)
    return result

def call_component(modules,name,args,log):
    env=dict(os.environ,MLFLOW_DISABLE_TELEMETRY="true",PYTHONUNBUFFERED="1")
    # Remove inherited PYTHONPATH; only Quant_Data converter needs its actual application root.
    env.pop("PYTHONPATH",None)
    if name=="Quant_Data":env["PYTHONPATH"]=str(modules.app(name))
    command=[str(modules.python(name)),*map(str,args)]
    with Path(log).open("ab") as out:
        subprocess.run(command,cwd=modules.app(name),env=env,stdout=out,stderr=subprocess.STDOUT,check=True)

@contextmanager
def reserve(root):
    path=Path(root)/".workflow.lock"
    with path.open("a") as f:
        try:fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise RuntimeError("A workflow is already running in this workspace")
        try:yield
        finally:fcntl.flock(f,fcntl.LOCK_UN)

def run_workflow(workspace,modules,profile_id,run_id=None,progress=lambda *args:None):
    workspace=Path(workspace).resolve();workspace.mkdir(parents=True,exist_ok=True)
    registry=Registry(workspace)
    profile_id=validate_name(profile_id);run_id=validate_name(run_id or uuid4().hex)
    root=workspace/"runs"/run_id
    with reserve(workspace):
        profile=get_profile(workspace,profile_id)
        revisions=component_revisions(modules)
        root.mkdir(parents=True,exist_ok=False)
        (root/"logs").mkdir();(root/"configs").mkdir()
        # The registry row belongs to this run only after a successful create.
        # Keep all subsequent preparation within the terminal failure boundary.
        registry.create(run_id,profile_id)
        stages=[]
        def stage(ordinal,name,fn):
            registry.start_stage(run_id,ordinal,name);progress(name,"RUNNING")
            try:
                artifact,digest,relative=fn()
            except Exception as exc:
                registry.finish_stage(run_id,name,"FAILED",message=str(exc)[:600]);raise
            item={"stage":name,"artifact_id":artifact,"manifest_sha256":digest,"relative_path":relative,
                  "parent_artifact":stages[-1]["artifact_id"] if stages else None}
            stages.append(item)
            registry.finish_stage(run_id,name,"COMPLETE",artifact,digest,relative)
            progress(name,"COMPLETE")
            return artifact
        try:
            registry.status(run_id,"RUNNING")
            write_json(root/"configs"/"profile.json",profile)
            data=profile["data"];sources=input_inventory(data);digest=stable_hash(sources)
            def check_component_sources():
                if component_revisions(modules)!=revisions:raise ValueError("Component source changed during workflow; rerun after edits")
            data_version=data["data_version"]+"-"+digest[:16]
            provider=root/"data"/"qlib_provider";provider.parent.mkdir()
            def check_sources():
                check_component_sources()
                if input_inventory(data)!=sources:raise ValueError("Input data changed during workflow")
            def data_stage():
                call_component(modules,"Quant_Data",[REPO_ROOT/"scripts/data_convert.py","--qfq",data["qfq_dir"],"--provider",provider],root/"logs/data.log")
                if data.get("fundamental_events_csv"):
                    call_component(modules,"Quant_Factor",[modules.repo("Quant_Factor")/"scripts/fundamentals/upstream/dump_pit.py","dump",
                        "--csv_path",data["fundamental_events_csv"],"--qlib_dir",provider,"--max_workers=1","--interval=quarterly","--overwrite=True"],root/"logs/data.log")
                check_sources()
                manifest={"schema_version":1,"artifact_type":"quant_data_provider","artifact_id":data_version,
                          "data_version":data_version,"source_sha256":sources,"source_note":data.get("source_note","user supplied"),
                          "provider_sha256":tree_inventory(provider),"components":revisions,"created_at":now()}
                if data.get("dataset_export_manifest"):
                    export=read_json(data["dataset_export_manifest"])
                    manifest["provenance"]={k:export[k] for k in ("dataset_id","snapshot_sha256","benchmark_id","benchmark_sha256","source_kind","benchmark_source_kind","fundamental_id","fundamental_sha256","fundamental_source_kind") if k in export}
                write_json(root/"data/manifest.json",manifest)
                return data_version,sha256(root/"data/manifest.json"),"data"
            stage(0,"data",data_stage)
            def factor_stage():
                check_sources()
                cfg={**profile["factor"],"provider_uri":str(provider),"data_version":data_version,"segments":profile["segments"]}
                cfg.setdefault("instruments","all")
                path=root/"configs/factor.json";write_json(path,cfg)
                call_component(modules,"Quant_Factor",["-m","quant_factor.cli","mine","--config",path,"--output",root/"factor"],root/"logs/factor.log")
                m,h=checked_manifest(root/"factor")
                if m["config"]["data_version"]!=data_version:raise ValueError("Data link mismatch")
                if m.get("selected_count",0)<1:raise ValueError("No eligible training factors; model stage stopped")
                if tree_inventory(provider)!=read_json(root/"data/manifest.json")["provider_sha256"]:raise ValueError("Provider changed after conversion")
                return m["run_id"],h,"factor"
            factor_id=stage(1,"factor",factor_stage)
            def model_stage():
                m=profile["model"];args=["-m","quant_factor.cli","model","--study",root/"factor","--output",root/"model",
                                        "--seed",m.get("seed",42),"--threads",m.get("threads",1),"--min-assets",m.get("min_assets",5)]
                if m.get("models"):args+=["--models",",".join(m["models"])]
                if m.get("params"):
                    p=root/"configs/model_params.json";write_json(p,m["params"]);args+=["--params",p]
                call_component(modules,"Quant_Factor",args,root/"logs/model.log")
                x,h=checked_manifest(root/"model")
                if x["upstream_run_id"]!=factor_id or x["upstream_manifest_sha256"]!=sha256(root/"factor/manifest.json") or x.get("test_used_in_fit") is not False:raise ValueError("Factor/model provenance mismatch")
                return x["run_id"],h,"model"
            model_id=stage(2,"model",model_stage)
            def strategy_stage():
                check_sources();cfg={**profile["strategy"],"model_run":str(root/"model"),"raw_dir":data["raw_dir"],
                                    "qfq_dir":data["qfq_dir"],"calendar":data.get("calendar") or str(provider/"calendars/day.txt"),
                                    "benchmark":data.get("benchmark"),"data_version":data_version}
                path=root/"configs/strategy.json";write_json(path,cfg)
                call_component(modules,"Quant_Strategy",["-m","quant_strategy.cli","research","--config",path,"--output",root/"strategy"],root/"logs/strategy.log")
                x,h=checked_manifest(root/"strategy")
                if x["upstream_manifest_sha256"]!=sha256(root/"model/manifest.json"):raise ValueError("Model/strategy link mismatch")
                check_sources()
                return x["run_id"],h,"strategy"
            stage(3,"strategy",strategy_stage)
            check_component_sources()
            result=read_json(root/"strategy/manifest.json")["status"]
            manifest={"schema_version":1,"run_id":run_id,"profile_id":profile_id,"status":"COMPLETE",
                      "research_outcome":result,"components":revisions,"artifact_dag":stages,"created_at":now(),
                      "warning":"Workflow complete does not mean a strategy qualified or is investable."}
            write_json(root/"manifest.json",manifest);registry.status(run_id,"COMPLETE",result)
            return manifest
        except Exception as exc:
            registry.status(run_id,"FAILED",str(exc)[:600])
            try:
                write_json(root/"failure.json",{"run_id":run_id,"status":"FAILED","error":str(exc)[:600],"completed_stages":stages})
            except OSError as evidence_error:
                # A second filesystem failure must not replace the original error.
                # The registry already records the terminal state when writable.
                exc.add_note(f"Failure evidence could not be written: {evidence_error}")
            raise

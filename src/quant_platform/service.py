"""Scoped services shared by CLI, local web console and MCP tools."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import RLock
from uuid import uuid4
import csv
import math

from .config import get_profile,validate_name
from .registry import Registry
from .util import read_json,sha256,stable_hash
from .workflow import run_workflow

def _value(value):
    if value is None or value=="":return None
    try:
        n=float(value)
        return n if math.isfinite(n) else None
    except (ValueError,TypeError):return str(value)[:400]

class ResearchService:
    def __init__(self,workspace,modules):
        self.workspace=Path(workspace).resolve();self.modules=modules
        self.registry=Registry(self.workspace);self.executor=ThreadPoolExecutor(max_workers=1)
        self.lock=RLock();self.active=None;self.active_profile=None

    def list_profiles(self):
        root=self.workspace/"profiles";root.mkdir(exist_ok=True)
        return [p.stem for p in sorted(root.glob("*.json")) if not p.is_symlink() and p.is_file()]

    def list_runs(self):
        # AI-facing responses contain IDs and states, not workstation filesystem paths.
        return [{k:v for k,v in row.items() if k!="message"} for row in self.registry.list()]

    def status(self,run_id):
        run=validate_name(run_id)
        try:r=self.registry.get(run)
        except KeyError:
            with self.lock:
                if run==self.active:return {"id":run,"status":"QUEUED"}
            raise
        return {**{k:v for k,v in r.items() if k not in {"stages","message"}},
                "outcome":r["message"] if r["status"]=="COMPLETE" else None,
                "stages":[{k:v for k,v in x.items() if k not in {"relative_path","message"}} for x in r["stages"]]}

    def start(self,profile_id,request_id=None):
        profile_id=validate_name(profile_id)
        if request_id is not None:request_id=validate_name(request_id)
        run=stable_hash({"workflow_request":request_id})[:32] if request_id else uuid4().hex
        get_profile(self.workspace,profile_id)
        with self.lock:
            if request_id:
                try:existing=self.registry.get(run)
                except KeyError:existing=None
                if existing is not None:
                    if existing["profile"]!=profile_id:raise ValueError("Request ID already belongs to another profile")
                    return {"run_id":run,"profile_id":profile_id,"status":existing["status"],"reused":True}
                if self.active==run:
                    if self.active_profile!=profile_id:raise ValueError("Request ID already belongs to another profile")
                    return {"run_id":run,"profile_id":profile_id,"status":"QUEUED","reused":True}
            if self.active:raise RuntimeError("A workflow is already active")
            self.active=run;self.active_profile=profile_id
            self.executor.submit(self._work,run,profile_id)
            return {"run_id":run,"profile_id":profile_id,"status":"QUEUED","reused":False}

    def _work(self,run,profile):
        try:run_workflow(self.workspace,self.modules,profile,run_id=run)
        except Exception as exc:
            # Ensure validation/lock failures before workflow registry creation are visible.
            try:self.registry.get(run)
            except KeyError:
                self.registry.create(run,profile);self.registry.status(run,"FAILED",str(exc)[:600])
        finally:
            with self.lock:self.active=None;self.active_profile=None

    def artifact(self,run_id,stage,filename):
        run=validate_name(run_id);record=self.registry.get(run)
        row=next((x for x in record["stages"] if x["name"]==stage and x["status"]=="COMPLETE"),None)
        if row is None:raise ValueError(f"{stage} not completed")
        base=(self.workspace/"runs"/run/row["relative_path"]).resolve()
        root=(self.workspace/"runs"/run).resolve()
        if not base.is_relative_to(root):raise ValueError("Invalid stage path")
        m=base/"manifest.json"
        if not m.is_file() or sha256(m)!=row["manifest_sha256"]:raise ValueError("Manifest checksum mismatch")
        obj=read_json(m)
        path=base/filename
        if not path.resolve().is_relative_to(base) or not path.is_file() or path.is_symlink():raise ValueError("Artifact unavailable")
        if sha256(path)!=obj.get("checksums",{}).get(filename):
            raise ValueError("Artifact checksum mismatch")
        return path

    def source_provenance(self,run_id):
        run=validate_name(run_id);record=self.registry.get(run)
        row=next((x for x in record["stages"] if x["name"]=="data" and x["status"]=="COMPLETE"),None)
        if row is None:return {"source_kind":"unknown","verification":"UNVERIFIED","warning":"No verified data snapshot yet."}
        root=(self.workspace/"runs"/run).resolve()
        base=(root/row["relative_path"]).resolve()
        if not base.is_relative_to(root):raise ValueError("Invalid data stage path")
        m=base/"manifest.json"
        if m.is_symlink() or not m.is_file() or sha256(m)!=row["manifest_sha256"]:raise ValueError("Data manifest checksum mismatch")
        doc=read_json(m);raw=doc.get("provenance",{})
        allowed={"user_provided","public_provider","licensed_provider","synthetic"}
        kind=raw.get("source_kind","unknown")
        if kind not in allowed:kind="unknown"
        return {"source_kind":kind,"verification":"USER_DECLARED_UNVERIFIED","data_version":doc.get("data_version"),
                "dataset_id":raw.get("dataset_id"),"benchmark_id":raw.get("benchmark_id"),"fundamental_id":raw.get("fundamental_id"),"snapshot_sha256":raw.get("snapshot_sha256"),"benchmark_sha256":raw.get("benchmark_sha256"),"fundamental_sha256":raw.get("fundamental_sha256"),
                "warning":"SYNTHETIC TEST ONLY: never interpret as real-market evidence." if kind=="synthetic" else "Historical source authenticity, data rights and revisions are not independently verified."}

    def factor_report(self,run_id,limit=15):
        limit=min(30,max(1,int(limit)))
        path=self.artifact(run_id,"factor","single_factor_report.csv")
        with path.open(newline="",encoding="utf-8") as handle:
            rows=[]
            for r in csv.DictReader(handle):
                rows.append({k:_value(v) for k,v in r.items() if k in {"factor","train_ic","train_rank_ic","train_abs_rank_ic","valid_ic","valid_rank_ic","test_ic","test_rank_ic","train_coverage","valid_coverage","test_coverage","train_icir","valid_icir","test_icir","train_valid_days","valid_valid_days","test_valid_days"}})
                if len(rows)>=limit:break
        return {"run_id":run_id,"provenance":self.source_provenance(run_id),"sorted_by":"train absolute RankIC only","factors":rows,
                "warning":"Historical evaluation only; test metrics are descriptive, not inputs for tuning."}

    def model_report(self,run_id):
        path=self.artifact(run_id,"model","model_comparison.csv")
        with path.open(newline="",encoding="utf-8") as handle:
            rows=[{k:_value(v) for k,v in r.items()} for r in list(csv.DictReader(handle))[:30]]
        return {"run_id":run_id,"provenance":self.source_provenance(run_id),"models":rows,"warning":"Validation comparisons are not future profitability."}

    def research_evidence(self,run_id):
        path=self.artifact(run_id,"strategy","ai_evidence.json")
        data=read_json(path)
        keys=("status","test_evaluated","candidate_count","validation_baseline_pass_count","validation_overview",
              "validation_cost_stress_tested_count","selection_rule","timing","accounting","benchmark_kind",
              "selected_policy","validation","validation_stress","test","test_rejection","test_cost_sensitivity",
              "test_block_bootstrap","test_regime_diagnostics","limitations","criteria","costs","universe_size","segments")
        # Deliberately omit raw data, local paths, security identifiers and personalized calls to trade.
        return {"run_id":run_id,"provenance":self.source_provenance(run_id),**{k:data[k] for k in keys if k in data},
                "warning":"Historical research only, no personalized recommendations, trade execution or guaranteed returns."}

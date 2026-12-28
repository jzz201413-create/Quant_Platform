"""Local-only Quant_strategy research console, aligned with Quant_Data UI."""
from __future__ import annotations
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime,timezone
from pathlib import Path
from threading import RLock
from uuid import uuid4
import argparse
import json
import os
import re

import pandas as pd
from fastapi import FastAPI,HTTPException,Request,Query
from fastapi.responses import FileResponse,JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware
import uvicorn

from .config import load
from .research import run,_safe

RUN_ID=re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,100}$")
FILES={"manifest.json","ai_evidence.json","analysis_prompt.md","validation_comparison.csv",
       "validation_cost_stress.csv","frozen_policy.json","strategy_candidate.json","test_cost_sensitivity.csv"}
for split in ("validation_selected","test_selected"):
    for name in ("daily_returns.csv","trade_log.csv","daily_holdings.parquet","instrument_daily_attribution.parquet",
                 "instrument_attribution.csv","monthly_returns.csv"):
        FILES.add(f"{split}/{name}")


def now():return datetime.now(timezone.utc).isoformat()


class Jobs:
    def __init__(self,root,runner=run):
        self.root=root.resolve()
        self.root.mkdir(parents=True,exist_ok=True)
        self.internal=self.root/".dashboard_jobs";self.internal.mkdir(exist_ok=True)
        self.store=self.internal/"jobs.json"
        self.lock=RLock()
        self.executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix="quant-strategy")
        self.runner=runner
        self.jobs={}
        if self.store.is_file():
            for item in json.loads(self.store.read_text(encoding="utf-8")):
                if item["status"] in {"QUEUED","RUNNING"}:
                    item.update(status="INTERRUPTED",finished_at=now(),error="Dashboard stopped before job completion")
                self.jobs[item["job_id"]]=item
            self._persist()

    def _persist(self):
        temp=self.internal/f".jobs-{uuid4().hex}.tmp"
        temp.write_text(json.dumps(_safe(list(self.jobs.values())),indent=2,ensure_ascii=False,allow_nan=False),encoding="utf-8")
        os.replace(temp,self.store)

    def _update(self,id,**fields):
        with self.lock:
            self.jobs[id].update(fields);self._persist()

    def submit(self,raw,input_base):
        if not isinstance(raw,dict):raise ValueError("Config must be a JSON object")
        raw=deepcopy(raw)
        # Relative input paths resolve against the server launch directory, not internal storage.
        for key in ("model_run","raw_dir","qfq_dir","calendar","benchmark"):
            if raw.get(key):
                p=Path(raw[key]).expanduser()
                raw[key]=str(p if p.is_absolute() else (input_base/p).resolve())
            elif key!="benchmark":raise ValueError(f"Required path: {key}")
        with self.lock:
            if any(j["status"] in {"QUEUED","RUNNING"} for j in self.jobs.values()):
                raise RuntimeError("A research job is already running")
            id=uuid4().hex
            cfg_path=self.internal/f"{id}.json"
            cfg_path.write_text(json.dumps(raw,indent=2),encoding="utf-8")
            try:
                cfg=load(cfg_path)
                if not cfg.model_run.is_dir() or not cfg.raw_dir.is_dir() or not cfg.qfq_dir.is_dir() or not cfg.calendar.is_file():
                    raise ValueError("One or more input paths do not exist")
            except Exception:
                cfg_path.unlink(missing_ok=True);raise
            self.jobs[id]={"job_id":id,"status":"QUEUED","created_at":now(),"started_at":None,
                           "finished_at":None,"current":0,"total":1,"message":"Queued","error":None,
                           "model_run":str(cfg.model_run),"result_status":None}
            self._persist()
            self.executor.submit(self._work,id,cfg)
            return deepcopy(self.jobs[id])

    def _work(self,id,cfg):
        self._update(id,status="RUNNING",started_at=now())
        try:
            result=self.runner(cfg,self.root/id,progress=lambda n,total,msg:self._update(id,current=n,total=total,message=msg))
            self._update(id,status="SUCCESS",message="Complete",result_status=result["status"],finished_at=now())
        except Exception as exc:
            self._update(id,status="FAILED",message="Failed",error=str(exc),finished_at=now())

    def list(self):
        with self.lock:return deepcopy(sorted(self.jobs.values(),key=lambda j:j["created_at"],reverse=True))

    def get(self,id):
        with self.lock:
            if id not in self.jobs:raise KeyError(id)
            return deepcopy(self.jobs[id])


def run_path(root,id):
    if not RUN_ID.fullmatch(id):raise HTTPException(404)
    path=(root/id).resolve()
    if not path.is_relative_to(root) or not path.is_dir() or not (path/"manifest.json").is_file():
        raise HTTPException(404,detail="Run not found")
    return path


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def create_app(root: Path,*,input_base=None,runner=run):
    root=Path(root).resolve();input_base=Path(input_base or Path.cwd()).resolve()
    jobs=Jobs(root,runner)
    app=FastAPI(title="Quant_strategy local research console",docs_url=None,redoc_url=None,openapi_url=None)
    app.add_middleware(TrustedHostMiddleware,allowed_hosts=["127.0.0.1","localhost","[::1]"])

    @app.middleware("http")
    async def require_local_origin(request,call_next):
        # Browser requests from external sites must not launch research jobs.
        origin=request.headers.get("origin")
        if origin and origin!=f"{request.url.scheme}://{request.headers.get('host')}":
            return JSONResponse(status_code=403,content={"detail":"Cross-origin requests are blocked"})
        response=await call_next(request)
        response.headers["X-Content-Type-Options"]="nosniff"
        response.headers["Cache-Control"]="no-store"
        return response

    @app.get("/")
    def index():
        return FileResponse(Path(__file__).parent/"static"/"index.html",media_type="text/html")

    @app.get("/api/health")
    def health():return {"status":"ok","module":"Quant_strategy","research_only":True}

    @app.post("/api/inspect-model")
    def inspect_model(body:dict):
        try:
            if set(body)!={"model_run"} or not isinstance(body["model_run"],str):raise ValueError("Expected model_run")
            path=Path(body["model_run"]).expanduser()
            path=path if path.is_absolute() else input_base/path
            manifest=read_json(path/"manifest.json")
            if manifest.get("artifact_type")!="multifactor_model_run" or manifest.get("test_used_in_fit") is not False:
                raise ValueError("Not a supported Quant_Factor model run")
            return {"models":list(manifest["model_parameters"]),"segments":manifest["segments"],
                    "data_version":manifest.get("data_version","unknown")}
        except Exception as exc:raise HTTPException(400,detail=str(exc)) from exc

    @app.post("/api/jobs",status_code=202)
    def submit(body:dict):
        try:return jobs.submit(body,input_base)
        except RuntimeError as exc:raise HTTPException(409,detail=str(exc)) from exc
        except Exception as exc:raise HTTPException(400,detail=str(exc)) from exc

    @app.get("/api/jobs")
    def list_jobs():return jobs.list()

    @app.get("/api/jobs/{id}")
    def get_job(id:str):
        try:return jobs.get(id)
        except KeyError:raise HTTPException(404)

    @app.get("/api/runs")
    def runs():
        result=[]
        for path in root.iterdir():
            if not path.is_dir() or path.is_symlink() or not RUN_ID.fullmatch(path.name):continue
            try:
                man=read_json(path/"manifest.json")
                if not (path/"ai_evidence.json").is_file() or "test_evaluated" not in man:continue
                result.append({"id":path.name,"status":man["status"],"created_at":man["created_at"],
                               "test_evaluated":man["test_evaluated"]})
            except (OSError,ValueError,KeyError):continue
        return sorted(result,key=lambda x:x["created_at"],reverse=True)

    @app.get("/api/runs/{id}")
    def inspect_run(id:str):
        base=run_path(root,id);e=read_json(base/"ai_evidence.json")
        comparison=pd.read_csv(base/"validation_comparison.csv").sort_values("net_return",ascending=False).head(50)
        tables={"validation_top":json.loads(comparison.to_json(orient="records"))}
        for split in ("test_selected","validation_selected"):
            f=base/split/"daily_returns.csv"
            if f.is_file():
                d=pd.read_csv(f)
                benchmark_nav=d.nav.iloc[0]*(1+d.benchmark_return).cumprod()
                # The first daily row starts at initial NAV; use same scale for comparison.
                d["benchmark_nav"]=benchmark_nav
                tables[split]=json.loads(d[["date","nav","benchmark_nav","net_return","fee","cash_weight"]].to_json(orient="records"))
        return {"evidence":e,"tables":tables,
                "files":[n for n in sorted(FILES) if (base/n).is_file()]}

    @app.get("/api/runs/{id}/artifact")
    def artifact(id:str,name:str=Query(...)):
        base=run_path(root,id)
        if name not in FILES:raise HTTPException(404)
        path=(base/name).resolve()
        if not path.is_relative_to(base) or not path.is_file():raise HTTPException(404)
        return FileResponse(path,filename=path.name)

    app.state.jobs=jobs
    return app


def serve(root,port):
    if not 1<=port<=65535:raise ValueError("Invalid port")
    print(f"Quant_strategy research console: http://127.0.0.1:{port}")
    uvicorn.run(create_app(root),host="127.0.0.1",port=port,access_log=False)


def main():
    p=argparse.ArgumentParser(description="Run Quant_strategy local dashboard")
    p.add_argument("--root",type=Path,default=Path("runs"));p.add_argument("--port",type=int,default=8767)
    a=p.parse_args();serve(a.root,a.port)

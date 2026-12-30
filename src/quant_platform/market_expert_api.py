"""Bounded local bridge to the single synthetic expert core.

The platform environment does not need sklearn/scipy. Computation is isolated in
the existing Factor interpreter; no HTTP request can select paths or execute code.
"""
import json,os,subprocess
from pathlib import Path
from threading import Lock

ROOT=Path(__file__).resolve().parent/"market_expert"
MAX_BODY=131072

class ExpertError(Exception):
    def __init__(self,status,detail):self.status=status;self.detail=detail

class ExpertService:
    def __init__(self,modules=None,python_path=None,constraint_enabled=False):
        self.lock=Lock();self.python=None
        self.constraint_enabled=(constraint_enabled is True)
        try:
            p=Path(python_path or modules.python("Quant_Factor"))
            if p.is_file():self.python=p.absolute()
        except (AttributeError,ValueError,OSError,KeyError):pass

    def examples(self):
        if not self.python:
            result={"available":False,"mode":"SYNTHETIC_ONLY","reason":"Local Factor interpreter unavailable"}
        else:
            result={"available":True,"mode":"SYNTHETIC_ONLY","frozen_examples":[json.loads((ROOT/"profiles"/n).read_text("utf-8")) for n in ("baseline_market_v1.json","classroom_v2.json")],
                    "execution_allowed":False,"real_allowed":False}
        if self.constraint_enabled:
            from .market_expert.constraint_bridge import constraint_examples, SandboxError
            try: result["constraint_sandbox"]=constraint_examples()
            except (SandboxError,OSError):result["constraint_sandbox"]={"available":False,"reason":"Synthetic constraint integrity check failed"}
        return result

    def run(self,action,body):
        if action=="evaluate_intent" and self.constraint_enabled:
            if type(body) is not bytes or not 0<len(body)<=MAX_BODY:raise ExpertError(422,"Invalid expert request")
            if not self.lock.acquire(blocking=False):raise ExpertError(409,"Expert calculation already running")
            try:
                from .market_expert.constraint_bridge import evaluate_intent, SandboxError
                try:return evaluate_intent(body)
                except SandboxError as exc:raise ExpertError(exc.status,exc.detail)
                except (OSError,ValueError,TypeError,OverflowError,RecursionError):raise ExpertError(503,"Local synthetic constraint unavailable")
            finally:self.lock.release()
        if not self.python:raise ExpertError(503,"Local Factor interpreter unavailable")
        if action not in {"validate","evaluate","compare"} or type(body) is not bytes or not 0<len(body)<=MAX_BODY:
            raise ExpertError(422,"Invalid expert request")
        if not self.lock.acquire(blocking=False):raise ExpertError(409,"Expert calculation already running")
        try:
            env={k:os.environ[k] for k in ("PATH","LANG","LC_ALL","TZ","TMPDIR","TEMP","SYSTEMROOT","WINDIR") if k in os.environ}
            env.update(PYTHONPATH=str(ROOT.parent),PYTHONNOUSERSITE="1",PYTHONDONTWRITEBYTECODE="1",PYTHONIOENCODING="utf-8",
                       OPENBLAS_NUM_THREADS="1",MKL_NUM_THREADS="1",OMP_NUM_THREADS="1",BLIS_NUM_THREADS="1",MLFLOW_DISABLE_TELEMETRY="true")
            try:
                p=subprocess.run([str(self.python),"-B","-m","market_expert.worker",action],
                    input=body,stdout=subprocess.PIPE,stderr=subprocess.PIPE,cwd=ROOT,env=env,timeout=90,check=False)
            except (OSError,subprocess.TimeoutExpired):raise ExpertError(503,"Local synthetic expert unavailable")
            if len(p.stdout)>1048576:raise ExpertError(503,"Expert response exceeded limit")
            try:result=json.loads(p.stdout)
            except (UnicodeError,ValueError):raise ExpertError(503,"Local synthetic expert dependency or calculation failed")
            if not isinstance(result,dict):raise ExpertError(503,"Unexpected expert response")
            if p.returncode==2:
                if not isinstance(result.get("error"),str):raise ExpertError(422,"Invalid expert profile")
                raise ExpertError(422,{k:result[k] for k in ("error","path","reason","retryable") if k in result})
            if p.returncode!=0:raise ExpertError(503,"Local synthetic expert dependency or calculation failed")
            return result
        finally:self.lock.release()

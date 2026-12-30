"""Local-only unified research dashboard."""
from pathlib import Path
from contextlib import ExitStack
import subprocess
import secrets
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel, ConfigDict
from .service import ResearchService
from .datasets import DatasetStore
from .codex_bridge import CodexBridge, CodexError
from .market_expert_api import ExpertService, ExpertError, MAX_BODY
from starlette.concurrency import run_in_threadpool

class Start(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile_id: str

class Prompt(BaseModel):
    model_config = ConfigDict(extra="forbid")
    prompt: str

class Seal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dataset_id: str
    confirmed: bool

def create_app(service, component_links=False, codex=None, expert=None, expert_constraints=False):
    token=secrets.token_urlsafe(32)
    store=DatasetStore(service.workspace)
    expert=expert if expert is not None else ExpertService(service.modules,constraint_enabled=expert_constraints)
    app=FastAPI(title="Quant Platform",docs_url=None,redoc_url=None,openapi_url=None)
    app.add_middleware(TrustedHostMiddleware,allowed_hosts=["localhost","127.0.0.1","testserver"])
    @app.middleware("http")
    async def protect(request:Request,call_next):
        if request.method not in {"GET","HEAD"}:
            origin=request.headers.get("origin")
            if origin and origin not in (f"http://{request.headers.get('host')}",f"https://{request.headers.get('host')}"):
                return JSONResponse({"detail":"Cross-origin workflow start denied"},status_code=403)
        if (request.url.path.startswith("/api/codex/") or (request.url.path.startswith("/api/expert/") and request.method=="POST") or request.url.path == "/api/data/seal") and not secrets.compare_digest(request.headers.get("X-Quant-Session",""),token):
            return JSONResponse({"detail":"Local session required"},status_code=403)
        response=await call_next(request)
        response.headers["Cache-Control"]="no-store"
        response.headers["X-Content-Type-Options"]="nosniff"
        response.headers["X-Frame-Options"]="DENY"
        response.headers["Content-Security-Policy"]="default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        return response
    def invoke(f,*args):
        try:return f(*args)
        except KeyError:raise HTTPException(404,"Unknown workflow")
        except FileNotFoundError:raise HTTPException(404,"Profile or evidence unavailable")
        except ValueError:raise HTTPException(422,"Invalid identifier or unavailable evidence")
        except RuntimeError:raise HTTPException(409,"Workflow already running")
    @app.get("/",response_class=HTMLResponse)
    def home():
        return (Path(__file__).parent/"static/index.html").read_text().replace("COMPONENT_LINKS",str(component_links).lower()).replace("CODEX_AVAILABLE",str(codex is not None).lower()).replace("SESSION_TOKEN",token)
    @app.get("/api/profiles")
    def profiles():return {"profiles":service.list_profiles()}
    @app.get("/api/runs")
    def runs():return {"runs":service.list_runs()}
    @app.get("/api/runs/{run_id}")
    def status(run_id:str):return invoke(service.status,run_id)
    @app.get("/api/runs/{run_id}/factors")
    def factors(run_id:str):return invoke(service.factor_report,run_id)
    @app.get("/api/runs/{run_id}/models")
    def models(run_id:str):return invoke(service.model_report,run_id)
    @app.get("/api/runs/{run_id}/evidence")
    def evidence(run_id:str):return invoke(service.research_evidence,run_id)
    @app.post("/api/start",status_code=202)
    def start(body:Start):return invoke(service.start,body.profile_id)
    @app.get("/api/data")
    def datasets():return {"datasets":store.list()}
    @app.get("/api/data/{dataset_id}")
    def dataset_info(dataset_id:str):return invoke(store.inspect,dataset_id,5)
    @app.post("/api/data/seal")
    def seal(body:Seal):
        if not body.confirmed:raise HTTPException(403,"Manual confirmation required")
        return invoke(store.seal,body.dataset_id)
    @app.get("/api/expert/examples")
    def expert_examples():return expert.examples()
    @app.post("/api/expert/{action}")
    async def expert_action(action:str,request:Request):
        if action not in {"validate","evaluate","compare"} and not (action=="evaluate_intent" and getattr(expert,"constraint_enabled",False) is True):
            raise HTTPException(404,"Unknown expert action")
        if request.headers.get("content-type","").split(";")[0].strip().lower()!="application/json":
            raise HTTPException(415,"JSON profile required")
        body=bytearray()
        async for chunk in request.stream():
            if len(body)+len(chunk)>MAX_BODY:raise HTTPException(413,"Expert profile too large")
            body.extend(chunk)
        try:return await run_in_threadpool(expert.run,action,bytes(body))
        except ExpertError as exc:raise HTTPException(exc.status,exc.detail)
    def codex_invoke(method,*args):
        if codex is None:raise HTTPException(404,"Codex panel disabled")
        try:return getattr(codex,method)(*args)
        except CodexError as exc:raise HTTPException(409,str(exc))
        except Exception:raise HTTPException(409,"Codex protocol did not complete; check CLI compatibility and local policy")
    @app.get("/api/codex/state")
    def codex_state():return codex_invoke("state")
    @app.post("/api/codex/connect")
    def codex_connect():return codex_invoke("connect")
    @app.post("/api/codex/send")
    def codex_send(body:Prompt):return codex_invoke("send",body.prompt)
    @app.post("/api/codex/interrupt")
    def codex_interrupt():return codex_invoke("interrupt")
    @app.post("/api/codex/new")
    def codex_new():return codex_invoke("new_thread")
    @app.post("/api/codex/disconnect")
    def codex_disconnect():
        codex_invoke("close")
        return codex_invoke("state")
    if codex is not None:
        @app.on_event("shutdown")
        def shutdown():codex.close()
    return app

def _stop(p):
    if p.poll() is None:
        p.terminate()
        try:p.wait(timeout=5)
        except subprocess.TimeoutExpired:p.kill();p.wait()

def serve(workspace,modules,port=8760,with_modules=False,codex_enabled=True,codex_write=False,expert_constraints=False):
    service=ResearchService(workspace,modules)
    if port in (8765,8766,8767) and with_modules:raise ValueError("Central and module ports must differ")
    with ExitStack() as stack:
        if with_modules:
            # Detailed module UIs inspect the latest existing run snapshot.
            runs=service.list_runs()
            run_root=workspace/"runs"/runs[0]["id"] if runs else workspace/"module_views"
            run_root.mkdir(parents=True,exist_ok=True)
            specs=[("Quant_Data",["run_dashboard.py","--host","127.0.0.1","--port","8765"]),
                   ("Quant_Factor",["-m","quant_factor.cli","dashboard","--run-root",str(run_root),"--port","8766"]),
                   ("Quant_Strategy",["-m","quant_strategy.cli","dashboard","--root",str(run_root),"--port","8767"])]
            for name,args in specs:
                log=stack.enter_context((workspace/f"{name}-dashboard.log").open("ab"))
                process=subprocess.Popen([str(modules.python(name)),*args],cwd=modules.app(name),stdout=log,stderr=subprocess.STDOUT)
                stack.callback(_stop,process)
        bridge=CodexBridge(workspace,modules.root,codex_write) if codex_enabled else None
        if bridge:stack.callback(bridge.close)
        uvicorn.run(create_app(service,with_modules,bridge,expert_constraints=expert_constraints),host="127.0.0.1",port=port)

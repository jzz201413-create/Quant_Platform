"""Local dashboard API with allowlisted read-only research report endpoints."""
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from urllib.parse import urlsplit
import csv
import json
import math
import re

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from quant_factor.config import RunConfig
from quant_factor.dashboard.jobs import Jobs

RUN_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,160}\Z")
REPORTS = {
    "factor": ["single_factor_report.csv", "summary.csv", "selected.csv", "catalog.csv"],
    "model": ["model_comparison.csv", "model_metrics.csv", "feature_importance.csv"],
}
HOSTS = {"127.0.0.1", "localhost"}


def clean_json(value):
    if isinstance(value, dict):
        return {k: clean_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean_json(x) for x in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def safe_run(root: Path, name: str) -> Path:
    if not RUN_NAME.fullmatch(name):
        raise HTTPException(404, "Run not found")
    path = root / name
    if path.is_symlink() or not path.is_dir() or path.resolve().parent != root:
        raise HTTPException(404, "Run not found")
    return path


def safe_file(path: Path, name: str) -> Path:
    file = path / name
    if file.is_symlink() or not file.is_file() or file.resolve().parent != path:
        raise HTTPException(404, "Artifact not available")
    return file


def manifest(path):
    try:
        file = safe_file(path, "manifest.json")
        if file.stat().st_size > 8 * 1024 * 1024:
            raise ValueError("Manifest exceeds limit")
        raw = json.loads(file.read_text("utf-8"))
        if not isinstance(raw, dict) or raw.get("schema_version") != 1 or not raw.get("run_id"):
            raise ValueError("Incomplete research manifest")
        if raw.get("artifact_type") == "multifactor_model_run":
            kind = "model"
        elif raw.get("selection_split") == "train" and "config" in raw:
            kind = "factor"
        else:
            raise ValueError("Not a recognized Quant_Factor run")
        return kind, raw
    except (OSError, ValueError, TypeError) as exc:
        raise HTTPException(404, "Invalid research manifest") from exc


def run_info(name, path):
    kind, data = manifest(path)
    keys = ["run_id", "created_at", "data_version", "candidate_count", "selected_count",
            "fundamental_candidate_count", "rows", "model_count", "feature_count",
            "prediction_rows", "upstream_run_id", "label_expression", "selection_split",
            "training_split", "test_used_in_fit", "warning"]
    available = [key for key in REPORTS[kind] if (path / key).is_file() and not (path / key).is_symlink()]
    return clean_json({"name": name, "kind": kind, "reports": available,
                      "data_version": data.get("config", {}).get("data_version", data.get("data_version")),
                      **{k: data[k] for k in keys if k in data}})


def _config(payload):
    # No arbitrary config file import or output path from HTTP; only explicit data location.
    if not isinstance(payload, dict) or "quant_data_config" in payload:
        raise ValueError("Provide expanded factor configuration JSON")
    raw = dict(payload)
    provider = Path(raw.pop("provider_uri")).expanduser()
    if not provider.is_absolute():
        raise ValueError("provider_uri must be an absolute local Qlib directory")
    provider = provider.resolve()
    if not provider.is_dir() or not (provider / "features").is_dir():
        raise ValueError("Qlib provider not found (features/ directory required)")
    raw["provider_uri"] = provider
    config = RunConfig(**raw)
    # Qlib resolves universe names to files. Reject path separators/traversal.
    values = [config.instruments] if isinstance(config.instruments, str) else config.instruments
    if any(not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", s) or ".." in s for s in values):
        raise ValueError("Invalid instrument/universe name")
    if config.kernels > 32 or config.kernels > (os_cpu_count() or 1):
        raise ValueError("Qlib worker count exceeds local CPU count or 32")
    if len(config.windows) > 64 or any(type(n) is not int or not 2 <= n <= 252 for n in config.windows):
        raise ValueError("Factor windows must be integers 2–252 (up to 64)")
    if len(config.fundamental_fields) > 1000:
        raise ValueError("Too many PIT fields")
    normalized = asdict(config)
    normalized["provider_uri"] = str(provider)
    return normalized


def os_cpu_count():
    import os
    return os.cpu_count()


def create_app(root: str | Path = "runs"):
    root = Path(root).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    jobs = Jobs(root)

    @asynccontextmanager
    async def lifespan(app):
        yield
        jobs.shutdown()

    app = FastAPI(title="Quant_Factor Dashboard", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(HOSTS))
    app.state.jobs = jobs
    app.state.root = root

    @app.middleware("http")
    async def local_guard(request: Request, call_next):
        # Block cross-origin writes and DNS rebinding. A JSON request alone is
        # insufficient if a malicious browser page can issue redirects/fetches.
        origin = request.headers.get("origin")
        if origin:
            try:
                parsed = urlsplit(origin)
                if parsed.scheme != "http" or parsed.hostname not in HOSTS or parsed.netloc != request.headers.get("host"):
                    return JSONResponse({"detail": "Same-origin requests only"}, status_code=403)
            except ValueError:
                return JSONResponse({"detail": "Same-origin requests only"}, status_code=403)
        if request.method == "POST":
            if request.headers.get("x-quant-factor") != "dashboard":
                return JSONResponse({"detail": "Dashboard write header required"}, status_code=403)
            if not request.headers.get("content-type", "").startswith("application/json"):
                return JSONResponse({"detail": "JSON required"}, status_code=415)
            body = await request.body()
            if len(body) > 256 * 1024:
                return JSONResponse({"detail": "Configuration too large"}, status_code=413)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'"
        return response

    @app.get("/")
    def index():
        return FileResponse(Path(__file__).parent / "static" / "index.html")

    @app.get("/api/info")
    def info():
        return {"status": "ok", "run_root": str(root), "max_workers": 1,
                "models": ["ols", "ridge", "lasso", "nnls", "elastic_net", "random_forest", "lightgbm", "xgboost"]}

    @app.get("/api/runs")
    def runs():
        found = []
        for path in root.iterdir():
            if not RUN_NAME.fullmatch(path.name):
                continue
            try:
                found.append(run_info(path.name, safe_run(root, path.name)))
            except HTTPException:
                continue
        return sorted(found, key=lambda r: (r.get("created_at") or "", r["name"]), reverse=True)

    @app.get("/api/runs/{name}")
    def metadata(name: str):
        path = safe_run(root, name)
        _, data = manifest(path)
        return clean_json(data)

    @app.get("/api/runs/{name}/report/{report}")
    def report(name: str, report: str, offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500)):
        path = safe_run(root, name)
        kind, _ = manifest(path)
        if report not in REPORTS[kind]:
            raise HTTPException(404, "Report not supported")
        file = safe_file(path, report)
        if file.stat().st_size > 64 * 1024 * 1024:
            raise HTTPException(413, "Report too large for preview; access locally")
        try:
            with file.open(encoding="utf-8-sig", newline="") as source:
                reader = csv.reader(source)
                columns = next(reader, [])
                rows, total = [], 0
                for row in reader:
                    if offset <= total < offset + limit:
                        rows.append(row)
                    total += 1
            return {"columns": columns, "rows": rows, "offset": offset, "total": total,
                    "artifact": report}
        except (OSError, UnicodeError, csv.Error) as exc:
            raise HTTPException(422, "Cannot preview CSV report") from exc

    @app.get("/api/jobs")
    def list_jobs():
        return jobs.list()

    @app.get("/api/jobs/{job_id}")
    def job_detail(job_id: str):
        try:
            return {**jobs.get(job_id), "log": jobs.log(job_id)}
        except KeyError as exc:
            raise HTTPException(404, "Job not found") from exc

    @app.post("/api/mine", status_code=202)
    async def mine(request: Request):
        try:
            config = _config(await request.json())
            return jobs.submit("factor", ["mine", "--config", ("config.json", config)], config)
        except (TypeError, KeyError, ValueError, OSError) as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.post("/api/model", status_code=202)
    async def model(request: Request):
        try:
            data = await request.json()
            if not isinstance(data, dict):
                raise ValueError("Expected model configuration object")
            path = safe_run(root, data["study"])
            kind, study = manifest(path)
            if kind != "factor" or not study.get("selected_count", 0):
                raise ValueError("Select a completed factor run with selected factors")
            allowed = set(info()["models"])
            names = data.get("models", [])
            if not isinstance(names, list) or not names or any(not isinstance(n, str) for n in names) or set(names) - allowed or len(names) != len(set(names)):
                raise ValueError("Invalid model names")
            seed, threads, assets = (data.get("seed", 42), data.get("threads", 1), data.get("min_assets", 5))
            if (type(seed) is not int or not 0 <= seed < 2**32 or type(threads) is not int
                or not 1 <= threads <= min(32, os_cpu_count() or 1) or type(assets) is not int or assets < 3):
                raise ValueError("Invalid seed, threads or min_assets")
            params = data.get("params", {})
            if (not isinstance(params, dict) or set(params) - set(names) or
                any(not isinstance(v, dict) or
                    any(type(x) not in {float, int} or not math.isfinite(x) for x in v.values())
                    for v in params.values())):
                raise ValueError("Model parameters must be finite numbers for requested models")
            args = ["model", "--study", str(path), "--models", ",".join(names), "--seed", str(seed),
                    "--threads", str(threads), "--min-assets", str(assets)]
            if params:
                args += ["--params", ("params.json", params)]
            return jobs.submit("model", args, data)
        except (TypeError, KeyError, ValueError, OSError) as exc:
            raise HTTPException(422, str(exc)) from exc

    return app


def serve(root="runs", port=8766):
    import uvicorn
    uvicorn.run(create_app(root), host="127.0.0.1", port=port, reload=False, access_log=False)

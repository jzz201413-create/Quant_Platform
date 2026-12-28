"""MCP Apps-specific UI and safer orchestration for local plugin development."""
from pathlib import Path
from typing import Any
from .config import get_profile,validate_name
from .util import read_json
from .workflow import input_inventory
from .datasets import DatasetStore
from .plugin_security import guard_tool

RESOURCE_URI="ui://quant-platform/research-dashboard.html"
MIME_TYPE="text/html;profile=mcp-app"

def provenance(service,run_id):
    return service.source_provenance(run_id)

def plugin_profile(service,profile_id):
    profile_id=validate_name(profile_id)
    profile=get_profile(service.workspace,profile_id)
    data=profile["data"]
    root=service.workspace/"dataset_exports"/profile_id
    path=data.get("dataset_export_manifest")
    if root.is_symlink() or root.parent.is_symlink() or not root.resolve().is_relative_to(service.workspace.resolve()) or not path or Path(path).resolve()!=root.resolve()/"export_manifest.json":
        raise ValueError("Plugin runs require an ingested, sealed dataset profile")
    # Enforce that these are app-managed data exports, not arbitrary user paths.
    expected={"raw_dir":root/"raw","qfq_dir":root/"qfq","calendar":root/"calendar.txt","benchmark":root/"benchmark.csv"}
    if data.get("fundamental_events_csv"):expected["fundamental_events_csv"]=root/"fundamental_events"
    if any(Path(data[k]).resolve()!=v.resolve() for k,v in expected.items()):
        raise ValueError("Unsupported plugin profile")
    if any(v.is_symlink() for v in expected.values()) or Path(path).is_symlink():raise ValueError("Dataset exports cannot use symlinks")
    input_inventory(data)
    export=read_json(path);store=DatasetStore(service.workspace)
    d=store.sealed(export["dataset_id"]);b=store.sealed(export["benchmark_id"])
    if (d["snapshot_sha256"]!=export["snapshot_sha256"] or d["spec"]["source_kind"]!=export["source_kind"] or
        b["snapshot_sha256"]!=export["benchmark_sha256"] or b["spec"]["source_kind"]!=export["benchmark_source_kind"]):
        raise ValueError("Dataset export provenance mismatch")
    if export.get("fundamental_id"):
        f=store.sealed(export["fundamental_id"])
        if f["snapshot_sha256"]!=export["fundamental_sha256"] or f["spec"]["source_kind"]!=export["fundamental_source_kind"] or not data.get("fundamental_events_csv"):
            raise ValueError("Fundamental export provenance mismatch")
    elif data.get("fundamental_events_csv"):raise ValueError("Fundamental snapshot must be sealed")
    return profile

def dashboard(service,run_id):
    status=service.status(run_id)
    data={"run_id":run_id,"workflow":status,"provenance":{"source_kind":"unknown","verification":"UNVERIFIED"},"metrics":{},"factors":[],"models":[],
          "warning":"Historical research only. Never a recommendation, investment instruction, or guaranteed return."}
    stages={s["name"]:s["status"] for s in status.get("stages",[])}
    if stages.get("data")=="COMPLETE":data["provenance"]=provenance(service,run_id)
    if stages.get("factor")=="COMPLETE":
        data["factors"]=[{k:r.get(k) for k in ("factor","train_ic","train_rank_ic","valid_ic","valid_rank_ic","valid_coverage")} for r in service.factor_report(run_id,8)["factors"]]
    if stages.get("model")=="COMPLETE":
        data["models"]=[{k:r.get(k) for k in ("model","train_rank_ic","valid_rank_ic","valid_coverage")} for r in service.model_report(run_id)["models"]]
    if stages.get("strategy")=="COMPLETE":
        ev=service.research_evidence(run_id);overview=ev.get("validation_overview") or {}
        top=overview.get("highest_net_policy") or {}
        data["metrics"]={"outcome":ev.get("status"),"candidate_count":ev.get("candidate_count"),"validation_pass_count":ev.get("validation_baseline_pass_count"),
                         "positive_net_count":overview.get("positive_net_count"),"positive_benchmark_excess_count":overview.get("positive_excess_count"),
                         "highest_validation_net_return":top.get("net_return"),"same_period_benchmark_return":top.get("benchmark_return"),
                         "test_evaluated":ev.get("test_evaluated"),"limitations":ev.get("limitations",[])}
    return data

def register_ui(server,service,read):
    html=Path(__file__).with_name("static").joinpath("mcp_dashboard.html").read_text(encoding="utf-8")
    @server.resource(RESOURCE_URI,name="quant-platform-dashboard",title="Quant Platform research dashboard",mime_type=MIME_TYPE,
                     description="Read-only research evidence and workflow status.",
                     meta={"ui":{"prefersBorder":True,"csp":{"connectDomains":[],"resourceDomains":[]}}})
    def widget()->str:return html
    @server.tool(title="Research dashboard",annotations=read,structured_output=True,meta={"ui":{"resourceUri":RESOURCE_URI}})
    @guard_tool()
    def show_research_dashboard(run_id:str)->dict[str,Any]:
        """Display the status and historical research evidence of a known run, even if it failed. Refresh using same run ID. No orders or recommendations."""
        return dashboard(service,run_id)
    @server.tool(title="Research data provenance",annotations=read,structured_output=True)
    @guard_tool()
    def get_research_provenance(run_id:str)->dict[str,Any]:
        """Check immutable data snapshot, synthetic vs supplied source and source-verification limits before interpreting research metrics."""
        return provenance(service,run_id)

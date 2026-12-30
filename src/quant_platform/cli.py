import argparse
import json
from pathlib import Path
from .config import Modules,register_profile
from .registry import Registry
from .workflow import run_workflow
from .service import ResearchService

def main():
    p=argparse.ArgumentParser(prog="quant-platform",description="Quant_Data → Quant_Factor → Quant_Strategy")
    p.add_argument("--workspace",type=Path,default=None)
    p.add_argument("--modules",type=Path,default=Path("modules"))
    sub=p.add_subparsers(dest="command",required=True)
    a=sub.add_parser("register-profile");a.add_argument("name");a.add_argument("config",type=Path)
    a=sub.add_parser("run");a.add_argument("profile");a.add_argument("--run-id")
    sub.add_parser("runs")
    s=sub.add_parser("status");s.add_argument("run_id")
    s=sub.add_parser("mcp");s.add_argument("--transport",choices=["stdio","streamable-http"],default="stdio");s.add_argument("--port",type=int,default=8770);s.add_argument("--plugin-dev",action="store_true",help="Enable MCP Apps research UI and explicit local dev workflow tools; never expose publicly");s.add_argument("--allow-ingest",action="store_true",help="Allow AI to create, append and seal local data snapshots");s.add_argument("--allow-start",action="store_true",help="Explicitly enable preconfigured local computation tools (stdio only)")
    s.add_argument("--read-data",action="store_true");s.add_argument("--no-seal",action="store_true")
    s=sub.add_parser("dashboard");s.add_argument("--port",type=int,default=8760);s.add_argument("--with-modules",action="store_true")
    s.add_argument("--codex",action=argparse.BooleanOptionalAction,default=True);s.add_argument("--codex-write",action="store_true",help="Explicitly enable scoped additive MCP research tools; sealing remains manual")
    s.add_argument("--expert-constraints",action="store_true",help="Enable isolated SYNTHETIC_ONLY constraint teaching action; default off")
    args=p.parse_args()
    workspace=(args.workspace or Path("plugin-work" if args.command=="mcp" and args.plugin_dev else "work")).resolve();modules=Modules(args.modules.resolve())
    if args.command=="register-profile":result={"profile":args.name,"saved":str(register_profile(workspace,args.name,args.config))}
    elif args.command=="run":result=run_workflow(workspace,modules,args.profile,args.run_id,lambda n,s:print(f"{n}: {s}",flush=True))
    elif args.command=="runs":result=Registry(workspace).list()
    elif args.command=="status":result=Registry(workspace).get(args.run_id)
    elif args.command=="mcp":
        from .mcp_server import build_server
        if args.allow_start and args.transport!="stdio" and not args.plugin_dev:p.error("Workflow start over HTTP requires explicit local plugin-dev mode")
        build_server(ResearchService(workspace,modules),args.allow_start,args.port,args.allow_ingest,args.plugin_dev,args.read_data,args.no_seal).run(args.transport);return
    else:
        from .dashboard import serve
        serve(workspace,modules,args.port,args.with_modules,args.codex,args.codex_write,args.expert_constraints);return
    print(json.dumps(result,indent=2,ensure_ascii=False))

if __name__=="__main__":main()

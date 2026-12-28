import argparse
import json
from pathlib import Path
from .config import load
from .research import run

def main():
    p=argparse.ArgumentParser(prog="quant-strategy",description="Offline, validation-selected portfolio research")
    subs=p.add_subparsers(dest="command",required=True)
    r=subs.add_parser("research")
    r.add_argument("--config",type=Path,required=True)
    r.add_argument("--output",type=Path,required=True)
    d=subs.add_parser("dashboard")
    d.add_argument("--root",type=Path,default=Path("runs"))
    d.add_argument("--port",type=int,default=8767)
    a=p.parse_args()
    if a.command=="dashboard":
        from .dashboard import serve
        serve(a.root,a.port)
        return
    result=run(load(a.config),a.output)
    print(json.dumps({"status":result["status"],"candidate_count":result["candidate_count"],
                      "test_evaluated":result["test_evaluated"],"output":str(a.output)},ensure_ascii=False,indent=2))

if __name__=="__main__":main()

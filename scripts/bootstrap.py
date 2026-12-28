#!/usr/bin/env python3
"""Install the vendored monorepo modules into separate Linux virtual environments."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import json

def call(args,cwd):subprocess.run([str(x) for x in args],cwd=cwd,check=True)
def output(args,cwd):return subprocess.check_output(args,cwd=cwd,text=True).strip()
def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--root",type=Path,default=Path(__file__).resolve().parents[1])
    ap.add_argument("--rust",action="store_true",help="Build Quant_Data Rust acceleration using its Linux setup script")
    args=ap.parse_args()
    if sys.version_info[:2]!=(3,12):raise RuntimeError("Python 3.12 required")
    root=args.root.resolve(); modules=root/"modules";modules.mkdir(exist_ok=True)
    lock=json.loads((root/"modules.lock.json").read_text())
    for name,spec in lock.items():
        path=modules/name
        if not path.is_dir():raise RuntimeError(f"{name} vendored source is missing; obtain the complete public repository, not a partial clone")
        app=path/"Quant_Data" if name=="Quant_Data" else path
        if name=="Quant_Data":
            env=dict(os.environ,PYTHON=sys.executable)
            subprocess.run(["bash",str(path/"scripts/setup_linux.sh")]+([] if args.rust else ["--python-only"]),check=True,env=env)
        else:
            v=app/".venv"
            if not (v/"bin/python").exists():call([sys.executable,"-m","venv",v],app)
            call([v/"bin/python","-m","pip","install","-e",app],app)
    v=root/".venv"
    if not (v/"bin/python").exists():call([sys.executable,"-m","venv",v],root)
    call([v/"bin/python","-m","pip","install","-e",f"{root}[dev]"],root)
    print("Ready: .venv/bin/quant-platform --help (all component source is local to this repository)")
if __name__=="__main__":main()

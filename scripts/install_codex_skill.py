#!/usr/bin/env python3
"""Install the reusable skill and a scoped local stdio MCP entry with the user's Codex CLI."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
from datetime import datetime

def fingerprint(folder):
    if not folder.is_dir() or folder.is_symlink():raise ValueError("Skill must be a regular directory")
    h=hashlib.sha256()
    for p in sorted(folder.rglob("*")):
        if p.is_symlink():raise ValueError("Refusing symlink in skill")
        if p.is_file():
            h.update(p.relative_to(folder).as_posix().encode()+b"\0"+p.read_bytes()+b"\0")
    return h.hexdigest()

def read_entry(codex,env):
    result=subprocess.run([codex,"mcp","get","quant-platform","--json"],text=True,capture_output=True,env=env)
    if result.returncode:
        if "No MCP server named 'quant-platform' found" in result.stderr or "No MCP server named 'quant-platform' found" in result.stdout:return None
        raise RuntimeError("Unable to inspect local Codex MCP registration. Run codex mcp list yourself to diagnose.")
    return json.loads(result.stdout)

def configure(root,home,enable_research=False,replace=False,skill_only=False):
    root=root.resolve();home=home.expanduser().resolve()
    skill=root/"skills"/"quant-platform-research";target=home/"skills"/skill.name
    if not (skill/"SKILL.md").is_file():raise FileNotFoundError("Missing source skill; use the repository's skill branch")
    source_hash=fingerprint(skill)
    if target.is_symlink():raise ValueError("Existing skill path is a symlink; inspect manually")
    if target.exists() and fingerprint(target)!=source_hash and not replace:
        raise RuntimeError("A different quant-platform-research skill exists. Inspect it or rerun --replace to preserve a backup and replace explicitly.")
    entry=None;created=False
    if not skill_only:
        interpreter=root/".venv/bin/python"
        if not interpreter.is_file():raise FileNotFoundError("Run python3.12 scripts/bootstrap.py first")
        codex=shutil.which("codex")
        if not codex:raise FileNotFoundError("Install the official Codex CLI first; sign in through its normal flow")
        env={**os.environ,"CODEX_HOME":str(home)}
        cmd=[str(interpreter),"-m","quant_platform.cli","--workspace",str(root/"plugin-work"),"--modules",str(root/"modules"),"mcp","--plugin-dev","--read-data","--transport","stdio"]
        if enable_research:cmd+=["--allow-ingest","--allow-start"]
        entry=read_entry(codex,env)
        if entry:
            old=entry.get("transport",{})
            same=old.get("type")=="stdio" and old.get("command")==cmd[0] and old.get("args")==cmd[1:] and entry.get("enabled",False)
            if not same and not replace:raise RuntimeError("An existing quant-platform MCP entry differs. Inspect or explicitly use --replace; no configuration changed.")
            if not same:
                # Save only the previous entry's command/args/metadata privately on the user's machine; do not expose secrets in chat.
                backup=home/("quant-platform-mcp-backup-"+datetime.now().strftime("%Y%m%d-%H%M%S")+".json")
                fd=os.open(backup,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
                with os.fdopen(fd,"w") as f:json.dump(entry,f,indent=2)
                subprocess.run([codex,"mcp","remove","quant-platform"],check=True,env=env)
        else:same=False
        if not same:
            subprocess.run([codex,"mcp","add","quant-platform","--",*cmd],check=True,env=env)
            verified=read_entry(codex,env)
            if not verified or verified["transport"]["command"]!=cmd[0] or verified["transport"]["args"]!=cmd[1:]:raise RuntimeError("MCP entry verification failed")
            created=True
    target.parent.mkdir(parents=True,exist_ok=True)
    if target.exists() and fingerprint(target)!=source_hash:
        backup=home/"skill-backups"/(skill.name+"-"+datetime.now().strftime("%Y%m%d-%H%M%S"))
        backup.parent.mkdir(exist_ok=True);target.rename(backup)
    if not target.exists():shutil.copytree(skill,target)
    if fingerprint(target)!=source_hash:raise RuntimeError("Skill verification failed")
    print(json.dumps({"skill":str(target),"mcp_registered":not skill_only,"mcp_changed":created,"research_tools_enabled":enable_research and not skill_only},ensure_ascii=False,indent=2))
    return target

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--codex-home",type=Path,default=Path(os.environ.get("CODEX_HOME",Path.home()/".codex")))
    ap.add_argument("--enable-research",action="store_true",help="Enable data ingestion and local computation tools; actions still require appropriate user intent")
    ap.add_argument("--replace",action="store_true",help="Explicitly replace conflicting entries, preserving local backups")
    ap.add_argument("--skill-only",action="store_true",help="Install only skill instructions; backend MCP is still needed for actual research")
    a=ap.parse_args()
    configure(Path(__file__).resolve().parents[1],a.codex_home,a.enable_research,a.replace,a.skill_only)
if __name__=="__main__":main()

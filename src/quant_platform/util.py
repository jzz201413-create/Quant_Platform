import hashlib
import json
import os
import tempfile
from pathlib import Path
from math import isfinite
from datetime import datetime,timezone

def now():return datetime.now(timezone.utc).isoformat()
def sha256(path):
    h=hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda:f.read(1<<20),b""):h.update(chunk)
    return h.hexdigest()

def stable_hash(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()).hexdigest()

def read_json(path):return json.loads(Path(path).read_text(encoding="utf-8"))
def write_json(path,obj):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    fd,name=tempfile.mkstemp(dir=path.parent,prefix=".tmp-")
    try:
        with os.fdopen(fd,"w",encoding="utf-8") as f:json.dump(obj,f,indent=2,ensure_ascii=False,allow_nan=False)
        os.replace(name,path)
    finally:
        if os.path.exists(name):os.unlink(name)
def file_inventory(root,pattern):
    root=Path(root)
    files=sorted(root.glob(pattern))
    if not files:raise ValueError(f"No matching input files in {root}")
    if any(not p.is_file() or p.is_symlink() for p in files):raise ValueError("Only ordinary input files are supported")
    return {str(p.relative_to(root)):sha256(p) for p in files}

def tree_inventory(root):
    root=Path(root)
    files=sorted(p for p in root.rglob("*") if p.is_file())
    if not files:raise ValueError("Empty artifact directory")
    if any(p.is_symlink() for p in root.rglob("*")):raise ValueError("Symlinks not permitted in artifacts")
    return {str(p.relative_to(root)):sha256(p) for p in files}

def checked_manifest(root):
    root=Path(root).resolve()
    obj=read_json(root/"manifest.json")
    checksums=obj.get("checksums")
    if not isinstance(checksums,dict) or not checksums:raise ValueError("Missing upstream checksums")
    for name,expected in checksums.items():
        path=root/name
        if not path.resolve().is_relative_to(root) or not path.is_file() or path.is_symlink():
            raise ValueError("Unsafe/missing artifact entry")
        if sha256(path)!=expected:raise ValueError(f"Artifact checksum mismatch: {name}")
    return obj,sha256(root/"manifest.json")

"""Single-worker CLI subprocess coordinator.

Each task gets its own process so Qlib global state and MLflow recorder state
cannot bleed into another dashboard job. Persist only local job metadata and
logs. Interrupted jobs are not silently repeated.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
import copy
import json
import os
import subprocess
import sys
from uuid import uuid4


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Jobs:
    def __init__(self, root: Path):
        self.root = root
        self.store = root / ".dashboard_jobs"
        if self.store.is_symlink():
            raise ValueError("Job directory must not be a symlink")
        self.store.mkdir(exist_ok=True)
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="factor")
        self.lock = RLock()
        self.records = {}
        for path in self.store.glob("*/job.json"):
            if path.is_symlink() or path.parent.is_symlink():
                continue
            try:
                record = json.loads(path.read_text("utf-8"))
                if record["id"] != path.parent.name:
                    continue
                if record["status"] in {"QUEUED", "RUNNING"}:
                    record.update(status="INTERRUPTED", finished_at=now(), error="Previous dashboard process stopped before completion; check artifact directory.")
                    self.save(record)
                self.records[record["id"]] = record
            except (OSError, ValueError, KeyError):
                continue

    def save(self, record):
        folder = self.store / record["id"]
        tmp = folder / "job.tmp"
        tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, folder / "job.json")

    def submit(self, kind, args, inputs):
        job_id = uuid4().hex
        folder = self.store / job_id
        folder.mkdir()
        output = f"{kind}-{job_id}"
        record = {"id": job_id, "kind": kind, "run": output, "status": "QUEUED",
                  "created_at": now(), "started_at": None, "finished_at": None, "error": None}
        arguments = []
        for item in args:
            if isinstance(item, tuple):
                name, data = item
                path = folder / name
                path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
                arguments.append(str(path))
            else:
                arguments.append(item)
        if inputs:
            (folder / "input.json").write_text(json.dumps(inputs, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
        with self.lock:
            self.records[job_id] = record
            self.save(record)
        try:
            self.executor.submit(self.run, job_id, arguments, output)
        except RuntimeError:
            with self.lock:
                record.update(status="FAILED", finished_at=now(), error="Dashboard worker is unavailable.")
                self.save(record)
            raise
        return self.get(job_id)

    def run(self, job_id, args, output):
        folder = self.store / job_id
        with self.lock:
            record = self.records[job_id]
            record.update(status="RUNNING", started_at=now())
            self.save(record)
        env = dict(os.environ, MLFLOW_DISABLE_TELEMETRY="true", PYTHONUNBUFFERED="1")
        # Run from the writable root; package imports via installed CLI.
        command = [sys.executable, "-u", "-m", "quant_factor.cli", *args, "--output", str(self.root / output)]
        try:
            with (folder / "run.log").open("wb") as log:
                completed = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT,
                                           cwd=self.root, env=env, check=False)
            if completed.returncode != 0:
                raise RuntimeError(f"Research process exited with status {completed.returncode}; see local log.")
            if not (self.root / output / "manifest.json").is_file():
                raise RuntimeError("Research process didn't produce a manifest.")
            status, error = "SUCCESS", None
        except Exception as exc:
            status, error = "FAILED", str(exc)
        with self.lock:
            record.update(status=status, finished_at=now(), error=error)
            self.save(record)

    def get(self, job_id):
        with self.lock:
            return copy.deepcopy(self.records[job_id])

    def list(self):
        with self.lock:
            return sorted((copy.deepcopy(v) for v in self.records.values()),
                          key=lambda record: record["created_at"], reverse=True)

    def log(self, job_id):
        self.get(job_id)
        file = self.store / job_id / "run.log"
        if file.is_symlink() or not file.is_file():
            return ""
        with file.open("rb") as source:
            source.seek(max(0, file.stat().st_size - 64 * 1024))
            return source.read(64 * 1024).decode("utf-8", errors="replace")

    def shutdown(self):
        self.executor.shutdown(wait=False, cancel_futures=True)

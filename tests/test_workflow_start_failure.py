"""Offline regressions for errors after a run has acquired its registry row."""
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from quant_platform import cli, workflow
from quant_platform.config import Modules, register_profile
from quant_platform.dashboard import create_app
from quant_platform.registry import Registry
from quant_platform.service import ResearchService
from quant_platform.util import write_json


@pytest.fixture
def setup_run(tmp_path, monkeypatch):
    for folder in ("raw", "qfq"):
        (tmp_path / folder).mkdir()
    p = tmp_path / "profile.json"
    write_json(p, {
        "schema_version": 1,
        "data": {"raw_dir": "raw", "qfq_dir": "qfq", "data_version": "synthetic"},
        "segments": {
            "train": ["2024-01-01", "2024-01-02"],
            "valid": ["2024-01-03", "2024-01-04"],
            "test": ["2024-01-05", "2024-01-06"],
        },
    })
    workspace = tmp_path / "work"
    modules = Modules(tmp_path / "modules")
    register_profile(workspace, "pilot", p)
    monkeypatch.setattr(workflow, "component_revisions", lambda _: {})
    # No data converter, model, or network request is allowed in these tests.
    monkeypatch.setattr(workflow, "call_component", lambda *args: pytest.fail("component invoked"))
    return workspace, modules


def inject_write_failure(monkeypatch, *, fail_sidecar=False):
    def fail(path, obj):
        name = Path(path).name
        if name == "profile.json":
            raise OSError("simulated profile persistence error")
        if fail_sidecar and name == "failure.json":
            raise OSError("simulated sidecar persistence error")
        return write_json(path, obj)
    monkeypatch.setattr(workflow, "write_json", fail)


def test_cli_prep_failure_is_terminal(setup_run, monkeypatch):
    workspace, modules = setup_run
    inject_write_failure(monkeypatch)
    monkeypatch.setattr(sys, "argv", [
        "quant-platform", "--workspace", str(workspace), "--modules", str(modules.root),
        "run", "pilot", "--run-id", "failed-preparation",
    ])
    with pytest.raises(OSError, match="profile persistence error"):
        cli.main()
    record = Registry(workspace).get("failed-preparation")
    assert record["status"] == "FAILED"
    assert record["finished_at"] and "profile persistence error" in record["message"]
    assert record["stages"] == []
    assert (workspace / "runs/failed-preparation/failure.json").is_file()


def test_sidecar_failure_does_not_mask_original(setup_run, monkeypatch):
    workspace, modules = setup_run
    inject_write_failure(monkeypatch, fail_sidecar=True)
    with pytest.raises(OSError, match="profile persistence error"):
        workflow.run_workflow(workspace, modules, "pilot", "failed-sidecar")
    assert Registry(workspace).get("failed-sidecar")["status"] == "FAILED"


def test_dashboard_run_failure_is_terminal(setup_run, monkeypatch):
    workspace, modules = setup_run
    inject_write_failure(monkeypatch)
    service = ResearchService(workspace, modules)
    try:
        client = TestClient(create_app(service))
        started = client.post("/api/start", json={"profile_id": "pilot"})
        assert started.status_code == 202
        run = started.json()["run_id"]
        service.executor.shutdown(wait=True)
        state = client.get(f"/api/runs/{run}")
        assert state.status_code == 200
        assert state.json()["status"] == "FAILED"
    finally:
        service.executor.shutdown(wait=True)


def test_duplicate_run_does_not_overwrite_terminal_success(setup_run):
    workspace, modules = setup_run
    reg = Registry(workspace)
    reg.create("existing", "pilot")
    reg.status("existing", "COMPLETE", "prior complete")
    (workspace / "runs/existing").mkdir(parents=True)
    with pytest.raises(FileExistsError):
        workflow.run_workflow(workspace, modules, "pilot", "existing")
    assert reg.get("existing")["status"] == "COMPLETE"
    assert reg.get("existing")["message"] == "prior complete"

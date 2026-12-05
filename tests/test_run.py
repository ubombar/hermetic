"""SPEC 3.5, 5: `hermetic run` records every outcome, with a fake ClickHouse and export."""

import json
import os
import subprocess
from pathlib import Path

import pytest

from hermetic import run as run_mod
from hermetic.errors import HermeticError
from hermetic.new import new

REAL_RUN = subprocess.run


class Fake:
    """Stands in for hermetic.clickhouse's calls; `fail` names the call that raises."""

    def __init__(self, fail: str | None = None):
        self.fail = fail

    def _maybe(self, name: str):
        if self.fail == name:
            raise RuntimeError(f"{name} exploded")

    def check_query_log(self, client):
        if self.fail == "check_query_log":
            raise HermeticError("cannot read system.query_log (Unknown table): enable it")

    def create_database(self, client, name, if_not_exists=False):
        self._maybe("create_database")

    def flush_logs(self, client):
        self._maybe("flush_logs")

    def query_log(self, client, ref, since, until):
        self._maybe("query_log")
        return [{"query": "SELECT 1", "type": "QueryFinish", "event_time": "t", "duration_ms": 1,
                 "read_rows": 1, "exception": None, "tables": ["src.x"]}]  # fmt: skip

    def tables_with_rows(self, client, database):
        self._maybe("tables_with_rows")
        return [{"name": f"{database}.t", "rows": 3}]


class FakeConnection:
    @classmethod
    def from_env(cls, env):
        return cls()

    def client(self):
        return object()

    def record(self, database):
        return {"host": "localhost", "port": 8123, "user": "me", "database": database}


@pytest.fixture
def workspace(initialised: Path) -> Path:
    new(initialised, [], "q", "c")
    return initialised


def patch(monkeypatch: pytest.MonkeyPatch, fake: Fake, exit_code: int = 0) -> None:
    for name in ("check_query_log", "create_database", "flush_logs", "query_log",
                 "tables_with_rows"):  # fmt: skip
        monkeypatch.setattr(run_mod.clickhouse, name, getattr(fake, name))
    monkeypatch.setattr(run_mod.clickhouse, "Connection", FakeConnection)

    def export(argv, **kwargs):
        if argv[0] != "uvx":
            return REAL_RUN(argv, **kwargs)
        out = Path(kwargs["env"]["HERMETIC_OUT"])
        (out / "summary.json").write_text(json.dumps({"answer": 541}))
        (kwargs["cwd"] / argv[-1]).write_text("<html></html>")
        return subprocess.CompletedProcess(argv, exit_code)

    monkeypatch.setattr(run_mod.subprocess, "run", export)


def record(result) -> dict:
    return json.loads((result.folder / "run.json").read_text())


def test_run_success_copies_summary(workspace: Path, monkeypatch: pytest.MonkeyPatch):
    patch(monkeypatch, Fake())
    result = run_mod.run(workspace, "Q0001", False, {})
    data = record(result)
    assert result.status == data["status"] == "success"
    assert data["failed_stage"] is None and data["error"] is None and data["exit_code"] == 0
    assert data["summary"] == {"answer": 541}
    assert data["tables_read"] == ["src.x"] and data["tables_created"][0]["rows"] == 3
    assert set(data["files"]) == {"report.html", "artifacts/summary.json"}
    assert not os.access(result.folder, os.W_OK)
    assert "success" in (result.folder / "run.log").read_text()


def test_run_preflight_failure_leaves_nothing(workspace: Path, monkeypatch: pytest.MonkeyPatch):
    patch(monkeypatch, Fake(fail="check_query_log"))
    with pytest.raises(HermeticError, match="cannot read system.query_log"):
        run_mod.run(workspace, "Q0001", False, {})
    assert not (workspace / ".hermetic/runs/Q0001").exists()


def test_run_crash_after_export_is_recorded(workspace: Path, monkeypatch: pytest.MonkeyPatch):
    """Feedback 1.1, 1.3, 1.4: a crash still writes run.json, run.log, read-only."""
    patch(monkeypatch, Fake(fail="query_log"))
    result = run_mod.run(workspace, "Q0001", False, {})
    data = record(result)
    assert result.status == data["status"] == "failed"
    assert data["failed_stage"] == result.failed_stage == "reading the query log"
    assert data["error"] == "query_log exploded" and data["exit_code"] == 0
    assert data["summary"] == {"answer": 541} and "report.html" in data["files"]
    log = (result.folder / "run.log").read_text()
    assert "failed while reading the query log" in log and "Traceback" in log
    assert not os.access(result.folder, os.W_OK)


def test_run_notebook_failure(workspace: Path, monkeypatch: pytest.MonkeyPatch):
    patch(monkeypatch, Fake(), exit_code=1)
    data = record(run_mod.run(workspace, "Q0001", False, {}))
    assert data["status"] == "failed" and data["failed_stage"] == "running the notebook"
    assert data["error"] == "the notebook exited with code 1: see export.log"
    assert data["queries"]  # still collected


def test_read_summary_ignores_non_objects(tmp_path: Path):
    (tmp_path / "artifacts").mkdir()
    assert run_mod.read_summary(tmp_path) is None
    (tmp_path / "artifacts/summary.json").write_text("[1, 2]")
    assert run_mod.read_summary(tmp_path) is None
    (tmp_path / "artifacts/summary.json").write_text("{broken")
    assert run_mod.read_summary(tmp_path) is None

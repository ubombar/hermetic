"""SPEC 3.7: `hermetic finish`, the agent's handover (run.json files written by hand here)."""

import json
import os
from pathlib import Path

import pytest
from conftest import commit_all, sh

from hermetic import explore, git
from hermetic.agent import prepare
from hermetic.errors import HermeticError
from hermetic.finish import finish
from hermetic.new import new


@pytest.fixture
def worktree(initialised: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(explore.tempfile, "gettempdir", lambda: str(tmp_path / "tmp"))
    new(initialised, [], "q", "c")
    path = initialised / ".claude/worktrees/q0001"
    prepare(initialised, "Q0001", path)
    return path


def add_run(worktree: Path, run: str, started: str, **fields) -> None:
    folder = worktree / ".hermetic/runs/Q0001" / run
    folder.mkdir(parents=True)
    record = {
        "ref": f"Q0001/{run}",
        "run": run,
        "status": "success",
        "forced": False,
        "started_at": started,
        "commit": git.head(worktree),
        **fields,
    }
    (folder / "run.json").write_text(json.dumps(record))
    commit_all(worktree, f"run {run}")


def test_finish_commits_the_handover(worktree: Path):
    add_run(worktree, "r0001", "2026-12-05T10:00:00Z", status="failed")
    add_run(worktree, "r0002", "2026-12-05T11:00:00Z")
    done = finish(worktree, "Q0001")
    assert done.ref == "Q0001/r0002" and done.commit == git.head(worktree)
    assert (
        sh(worktree, "git", "log", "-1", "--format=%B").strip()
        == "hermetic: finish Q0001\n\nRun: Q0001/r0002"
    )
    add_run(worktree, "r0003", "2026-12-05T12:00:00Z")  # resumed, then finished again
    assert finish(worktree, "Q0001").ref == "Q0001/r0003"


def test_finish_needs_a_successful_run_of_the_current_notebook(worktree: Path):
    with pytest.raises(HermeticError, match="has no run yet"):
        finish(worktree, "Q0001")
    add_run(worktree, "r0001", "2026-12-05T10:00:00Z", status="failed")
    with pytest.raises(HermeticError, match="latest run Q0001/r0001 did not succeed"):
        finish(worktree, "Q0001")
    add_run(worktree, "r0002", "2026-12-05T11:00:00Z", forced=True)
    with pytest.raises(HermeticError, match="was forced"):
        finish(worktree, "Q0001")
    add_run(worktree, "r0003", "2026-12-05T12:00:00Z")
    with (worktree / "workspace/notebook.py").open("a") as handle:
        handle.write("# later\n")
    with pytest.raises(HermeticError, match="uncommitted changes"):
        finish(worktree, "Q0001")
    commit_all(worktree, "edit after the run")
    with pytest.raises(HermeticError, match="notebook changed after the latest run"):
        finish(worktree, "Q0001")


def test_finish_refuses_while_exploring(worktree: Path):
    add_run(worktree, "r0001", "2026-12-05T10:00:00Z")
    (Path(explore.tempfile.gettempdir()) / "hermetic/Q0001").mkdir(parents=True)
    explore.write_server(
        "Q0001", {"pid": os.getpid(), "git_common_dir": str(git.common_dir(worktree))}
    )
    with pytest.raises(
        HermeticError, match="still running: stop it with `hermetic explore --stop`"
    ):
        finish(worktree, "Q0001")

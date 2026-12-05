"""SPEC 3.6: `hermetic ps`, from git, the notebook locks and the run records."""

import json
import os
from pathlib import Path

from conftest import commit_all, sh

from hermetic import git
from hermetic.agent import prepare
from hermetic.finish import finish
from hermetic.nb import lock
from hermetic.new import new
from hermetic.ps import Row, ps, table


def add_run(checkout: Path, ws: str, run: str, started: str, status: str = "success") -> None:
    folder = checkout / ".hermetic/runs" / ws / run
    folder.mkdir(parents=True)
    record = {"ref": f"{ws}/{run}", "run": run, "status": status, "forced": False,
              "started_at": started, "commit": git.head(checkout)}  # fmt: skip
    (folder / "run.json").write_text(json.dumps(record))
    commit_all(checkout, f"run {run}")


def start_kernel(checkout: Path, ws: str) -> None:
    workspace = checkout / ".hermetic/workspaces" / ws
    lock.write(workspace, lock.Lock(
        question=ws, url="http://localhost:1?access_token=t", notebook_id="nb", pid=os.getpid(),
        port=1, notebook=str(workspace / "notebook.py"), checkout=str(checkout), out="/tmp/o",
        started_at="2026-12-05T10:00:00Z", hermetic_version="test",
    ))  # fmt: skip


def test_ps_states(initialised: Path):
    """SPEC 3.6: new, working, finished, merged; the notebook and the latest run."""
    long_title = "How often do paths change per pair, over the whole of 2026?"
    for title in (long_title, "working", "finished", "merged"):
        new(initialised, [], title, "content")
    for ws in ("Q0002", "Q0003", "Q0004"):
        prepare(initialised, ws, initialised / ".claude/worktrees" / ws.lower())
    for ws in ("Q0003", "Q0004"):
        worktree = initialised / ".claude/worktrees" / ws.lower()
        add_run(worktree, ws, "r0001", "2026-12-05T10:00:00Z", status="failed")
        add_run(worktree, ws, "r0002", "2026-12-05T11:00:00Z")
        finish(worktree, ws)
    sh(initialised, "git", "merge", "-q", "--no-edit", "worktree-q0004")
    start_kernel(initialised / ".claude/worktrees/q0002", "Q0002")

    rows = ps(initialised, all_=True)
    assert rows == [
        Row("Q0001", "How often do paths change per pair, ove…", "new", "-", "-"),
        Row("Q0002", "working", "working", "running · 2 cells", "-"),
        Row("Q0003", "finished", "finished", "-", "r0002 success"),
        Row("Q0004", "merged", "merged", "-", "r0002 success"),
    ]
    assert [r.id for r in ps(initialised)] == ["Q0002", "Q0003", "Q0004"]  # no -a: not Q0001
    text = table(ps(initialised)).splitlines()
    assert text[0].split() == ["ID", "TITLE", "STATE", "NOTEBOOK", "LATEST", "RUN"]
    assert text[1] == "Q0002   working    working    running · 2 cells   -"


def test_ps_lists_a_live_notebook_of_the_main_checkout(initialised: Path):
    """SPEC 3.6: a question without a worktree shows up while its notebook runs."""
    new(initialised, [], "q", "c")
    assert ps(initialised) == []
    start_kernel(initialised, "Q0001")
    assert ps(initialised) == [Row("Q0001", "q", "new", "running · 2 cells", "-")]


def test_ps_finished_then_resumed_is_working(initialised: Path):
    """SPEC 3.6/3.7: after `finish`, a resumed agent's new commit makes it `working` again."""
    new(initialised, [], "q", "c")
    worktree = initialised / ".claude/worktrees/q0001"
    prepare(initialised, "Q0001", worktree)
    add_run(worktree, "Q0001", "r0001", "2026-12-05T10:00:00Z")
    finish(worktree, "Q0001")
    assert ps(initialised)[0].state == "finished"
    (worktree / "workspace/notes.md").write_text("more\n")
    commit_all(worktree, "more work")
    assert ps(initialised)[0].state == "working"
    assert ps(worktree)[0].state == "working"  # also from inside a worktree (cli refuses it)

"""SPEC 3.3: command lines only; the real session is checked by hand (docs/DEVELOPMENT.md)."""

from pathlib import Path

import pytest

from hermetic.agent import PERMISSIONS, plan
from hermetic.errors import HermeticError
from hermetic.new import new

CH = {"HERMETIC_CLICKHOUSE_USER": "u"}


def test_agent_new_session_command(initialised: Path):
    new(initialised, [], "q", "c")
    launch = plan(initialised / ".hermetic", "q0001", False, {"PATH": "/bin", **CH})
    assert launch.cwd == initialised
    assert launch.argv == [
        "claude", *PERMISSIONS, "-w", "q0001", "-n", "Q0001 · q", "--rc", "--",
        "Read .hermetic/workspaces/Q0001/CLAUDE.md first, then begin.",
    ]  # fmt: skip
    assert launch.env == {"PATH": "/bin", **CH, "HERMETIC_QUESTION": "Q0001"}


def test_agent_requires_committed_workspace(initialised: Path):
    (initialised / ".hermetic/workspaces/Q0001").mkdir()
    with pytest.raises(HermeticError, match="not in the current commit"):
        plan(initialised, "Q0001", False, CH)


def test_agent_existing_worktree_needs_resume(initialised: Path):
    new(initialised, [], "q", "c")
    (initialised / ".claude/worktrees/q0001").mkdir(parents=True)
    with pytest.raises(HermeticError, match="already exists, use --resume"):
        plan(initialised, "Q0001", False, CH)
    launch = plan(initialised, "Q0001", True, CH)
    assert launch.cwd == initialised / ".claude/worktrees/q0001"
    assert launch.argv == ["claude", *PERMISSIONS, "--continue", "--rc"]
    assert launch.env["HERMETIC_QUESTION"] == "Q0001"


def test_agent_resume_without_worktree_fails(initialised: Path):
    with pytest.raises(HermeticError, match="no worktree for Q0002, run without --resume"):
        plan(initialised, "Q0002", True, CH)


def test_agent_execs_claude_in_place(initialised: Path, tmp_path: Path):
    """The real CLI path: os.execvpe replaces hermetic with `claude` (a stub here)."""
    import os
    import subprocess
    import sys

    new(initialised, [], "q", "c")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "claude"
    stub.write_text(
        '#!/bin/sh\necho "cwd=$(pwd -P)"\necho "q=$HERMETIC_QUESTION"\nprintf "%s|" "$@"\n'
    )
    stub.chmod(0o755)
    env = {**os.environ, **CH, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}

    def agent_cli(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-m", "hermetic", "agent", *args],
            cwd=initialised / ".hermetic",
            env=env,
            capture_output=True,
            text=True,
        )

    started = agent_cli("Q0001")
    assert started.returncode == 0, started.stderr
    assert f"cwd={initialised}\n" in started.stdout and "q=Q0001\n" in started.stdout
    assert started.stdout.endswith(
        "-w|q0001|-n|Q0001 · q|--rc|--|"
        "Read .hermetic/workspaces/Q0001/CLAUDE.md first, then begin.|"
    )
    worktree = initialised / ".claude/worktrees/q0001"
    assert (worktree / "workspace/notebook.py").is_file()
    (worktree / "workspace").unlink()
    resumed = agent_cli("Q0001", "--resume")
    assert (worktree / "workspace").is_symlink()  # --resume restores the link
    assert f"cwd={initialised}/.claude/worktrees/q0001\n" in resumed.stdout
    assert resumed.stdout.endswith("--continue|--rc|")
    refused = agent_cli("Q0001")
    assert refused.returncode == 1
    assert refused.stderr == "error: worktree for Q0001 already exists, use --resume\n"


def test_agent_requires_clickhouse_settings(initialised: Path):
    """Missing HERMETIC_CLICKHOUSE_* fails before Claude starts, for new and --resume."""
    new(initialised, [], "q", "c")
    with pytest.raises(HermeticError, match="HERMETIC_CLICKHOUSE_USER is not set"):
        plan(initialised, "Q0001", False, {})
    (initialised / ".claude/worktrees/q0001").mkdir(parents=True)
    with pytest.raises(HermeticError, match="HERMETIC_CLICKHOUSE_PORT"):
        plan(initialised, "Q0001", True, {**CH, "HERMETIC_CLICKHOUSE_PORT": "http"})


def test_agent_name_sets_only_the_session_name(initialised: Path):
    """SPEC 3.3 --name: -n changes, the worktree (-w) stays the lowercase ID."""
    new(initialised, [], "q", "c")
    launch = plan(initialised, "Q0001", False, CH, name="  100th prime  ")
    k = len(PERMISSIONS)
    assert launch.argv[k + 1 : k + 6] == ["-w", "q0001", "-n", "Q0001 · 100th prime", "--rc"]
    launch = plan(initialised, "Q0001", False, CH, name="q0001 primes")
    assert launch.argv[k + 4] == "q0001 primes"
    for bad in ("", "-x", "two\nlines"):
        with pytest.raises(HermeticError, match="invalid session name"):
            plan(initialised, "Q0001", False, CH, name=bad)
    (initialised / ".claude/worktrees/q0001").mkdir(parents=True)
    with pytest.raises(HermeticError, match="--name only applies to a new session"):
        plan(initialised, "Q0001", True, CH, name="x")


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("What is the 100th prime number?", "Q0001 · What is the 100th prime number?"),
        ("  Prices vs. rates  ", "Q0001 · Prices vs. rates"),
        ("x" * 80, "Q0001 · " + "x" * 59 + "…"),
    ],
)
def test_default_session_name_from_question(initialised: Path, title: str, expected: str):
    """SPEC 3.3: the default name starts with the ID, then the question title."""
    new(initialised, [], title, "# Question: not this one\n")
    assert plan(initialised, "Q0001", False, CH).argv[len(PERMISSIONS) + 4] == expected


def test_default_session_name_with_edited_template(initialised: Path):
    from conftest import sh

    (initialised / ".hermetic/CLAUDE.md.template").write_text("{{QUESTION_TITLE}}\n")
    sh(initialised, "git", "commit", "-qam", "custom template")
    new(initialised, [], "Title", "c")
    assert plan(initialised, "Q0001", False, CH).argv[len(PERMISSIONS) + 4] == "Q0001 · New Session"


def two_workspaces_with_a_run(repo: Path) -> None:
    from conftest import commit_all

    new(repo, [], "first", "c")
    new(repo, [], "second", "c")
    run = repo / ".hermetic/runs/Q0001/r0001"
    run.mkdir(parents=True)
    (run / "run.json").write_text("{}\n")
    commit_all(repo, "a run of Q0001")


def test_prepare_shows_only_the_own_workspace(initialised: Path):
    """SPEC 3.3: sparse worktree without .hermetic/ except the workspace's own, plus the link."""
    from conftest import sh

    from hermetic.agent import prepare

    two_workspaces_with_a_run(initialised)
    worktree = initialised / ".claude/worktrees/q0002"
    prepare(initialised, "Q0002", worktree)
    assert sorted(p.name for p in (worktree / ".hermetic").iterdir()) == ["workspaces"]
    assert [p.name for p in (worktree / ".hermetic/workspaces").iterdir()] == ["Q0002"]
    assert (worktree / ".gitignore").is_file()
    link = worktree / "workspace"
    assert link.is_symlink() and str(link.readlink()) == ".hermetic/workspaces/Q0002"
    assert (link / "notebook.py").read_text().count('"Q0002"') == 1
    assert sh(worktree, "git", "status", "--porcelain") == ""
    assert sh(worktree, "git", "branch", "--show-current") == "worktree-q0002\n"
    assert sh(initialised, "git", "status", "--porcelain") == ""
    assert (initialised / ".hermetic/workspaces/Q0001").is_dir()  # main checkout untouched

    # The agent commits through the link and its runs; the link itself is never committed.
    with (link / "notebook.py").open("a") as handle:
        handle.write("# edited\n")
    (worktree / ".hermetic/runs/Q0002/r0002").mkdir(parents=True)
    (worktree / ".hermetic/runs/Q0002/r0002/run.json").write_text("{}\n")
    sh(worktree, "git", "add", "-A")
    sh(worktree, "git", "commit", "-q", "-m", "work")
    changed = sh(worktree, "git", "show", "--name-only", "--format=", "HEAD").split()
    assert changed == [
        ".hermetic/runs/Q0002/r0002/run.json",
        ".hermetic/workspaces/Q0002/notebook.py",
    ]
    sh(initialised, "git", "merge", "-q", "--no-edit", "worktree-q0002")
    assert "# edited" in (initialised / ".hermetic/workspaces/Q0002/notebook.py").read_text()
    assert not (initialised / "workspace").exists()


def test_agent_refuses_repo_with_own_workspace_folder_or_stale_branch(initialised: Path):
    from conftest import commit_all, sh

    new(initialised, [], "q", "c")
    sh(initialised, "git", "branch", "worktree-q0001")
    with pytest.raises(HermeticError, match="branch worktree-q0001 already exists"):
        plan(initialised, "Q0001", False, CH)
    sh(initialised, "git", "branch", "-D", "worktree-q0001")
    (initialised / "workspace").mkdir()
    (initialised / "workspace/data.txt").write_text("x")
    commit_all(initialised, "own workspace folder")
    with pytest.raises(HermeticError, match="has its own workspace/"):
        plan(initialised, "Q0001", False, CH)

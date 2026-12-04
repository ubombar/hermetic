"""SPEC 3.3: command lines only; the real session is checked by hand (README)."""

from pathlib import Path

import pytest

from hermetic.agent import plan
from hermetic.errors import HermeticError
from hermetic.new import new


def test_agent_new_session_command(initialised: Path):
    new(initialised, [], "q")
    launch = plan(initialised / ".hermetic", "q0001", False, {"PATH": "/bin"})
    assert launch.cwd == initialised
    assert launch.argv == [
        "claude", "-w", "q0001", "-n", "q0001", "--rc", "--",
        "Read .hermetic/workspaces/Q0001/CLAUDE.md first, then begin.",
    ]  # fmt: skip
    assert launch.env == {"PATH": "/bin", "HERMETIC_QUESTION": "Q0001"}


def test_agent_requires_committed_workspace(initialised: Path):
    (initialised / ".hermetic/workspaces/Q0001").mkdir()
    with pytest.raises(HermeticError, match="not in the current commit"):
        plan(initialised, "Q0001", False, {})


def test_agent_existing_worktree_needs_resume(initialised: Path):
    new(initialised, [], "q")
    (initialised / ".claude/worktrees/q0001").mkdir(parents=True)
    with pytest.raises(HermeticError, match="already exists, use --resume"):
        plan(initialised, "Q0001", False, {})
    launch = plan(initialised, "Q0001", True, {})
    assert launch.cwd == initialised / ".claude/worktrees/q0001"
    assert launch.argv == ["claude", "--continue", "--rc"]
    assert launch.env["HERMETIC_QUESTION"] == "Q0001"


def test_agent_resume_without_worktree_fails(initialised: Path):
    with pytest.raises(HermeticError, match="no worktree for Q0002, run without --resume"):
        plan(initialised, "Q0002", True, {})


def test_agent_execs_claude_in_place(initialised: Path, tmp_path: Path):
    """The real CLI path: os.execvpe replaces hermetic with `claude` (a stub here)."""
    import os
    import subprocess
    import sys

    new(initialised, [], "q")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "claude"
    stub.write_text(
        '#!/bin/sh\necho "cwd=$(pwd -P)"\necho "q=$HERMETIC_QUESTION"\nprintf "%s|" "$@"\n'
    )
    stub.chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}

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
        "-w|q0001|-n|q0001|--rc|--|Read .hermetic/workspaces/Q0001/CLAUDE.md first, then begin.|"
    )
    (initialised / ".claude/worktrees/q0001").mkdir(parents=True)
    resumed = agent_cli("Q0001", "--resume")
    assert f"cwd={initialised}/.claude/worktrees/q0001\n" in resumed.stdout
    assert resumed.stdout.endswith("--continue|--rc|")
    refused = agent_cli("Q0001")
    assert refused.returncode == 1
    assert refused.stderr == "error: worktree for Q0001 already exists, use --resume\n"

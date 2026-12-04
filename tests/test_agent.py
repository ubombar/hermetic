"""SPEC 3.3: command lines only; the real session is checked by hand (docs/DEVELOPMENT.md)."""

from pathlib import Path

import pytest

from hermetic.agent import plan
from hermetic.errors import HermeticError
from hermetic.new import new

CH = {"HERMETIC_CLICKHOUSE_USER": "u"}


def test_agent_new_session_command(initialised: Path):
    new(initialised, [], "q")
    launch = plan(initialised / ".hermetic", "q0001", False, {"PATH": "/bin", **CH})
    assert launch.cwd == initialised
    assert launch.argv == [
        "claude", "-w", "q0001", "-n", "Q0001 · New Session", "--rc", "--",
        "Read .hermetic/workspaces/Q0001/CLAUDE.md first, then begin.",
    ]  # fmt: skip
    assert launch.env == {"PATH": "/bin", **CH, "HERMETIC_QUESTION": "Q0001"}


def test_agent_requires_committed_workspace(initialised: Path):
    (initialised / ".hermetic/workspaces/Q0001").mkdir()
    with pytest.raises(HermeticError, match="not in the current commit"):
        plan(initialised, "Q0001", False, CH)


def test_agent_existing_worktree_needs_resume(initialised: Path):
    new(initialised, [], "q")
    (initialised / ".claude/worktrees/q0001").mkdir(parents=True)
    with pytest.raises(HermeticError, match="already exists, use --resume"):
        plan(initialised, "Q0001", False, CH)
    launch = plan(initialised, "Q0001", True, CH)
    assert launch.cwd == initialised / ".claude/worktrees/q0001"
    assert launch.argv == ["claude", "--continue", "--rc"]
    assert launch.env["HERMETIC_QUESTION"] == "Q0001"


def test_agent_resume_without_worktree_fails(initialised: Path):
    with pytest.raises(HermeticError, match="no worktree for Q0002, run without --resume"):
        plan(initialised, "Q0002", True, CH)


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
        "-w|q0001|-n|Q0001 · New Session|--rc|--|"
        "Read .hermetic/workspaces/Q0001/CLAUDE.md first, then begin.|"
    )
    (initialised / ".claude/worktrees/q0001").mkdir(parents=True)
    resumed = agent_cli("Q0001", "--resume")
    assert f"cwd={initialised}/.claude/worktrees/q0001\n" in resumed.stdout
    assert resumed.stdout.endswith("--continue|--rc|")
    refused = agent_cli("Q0001")
    assert refused.returncode == 1
    assert refused.stderr == "error: worktree for Q0001 already exists, use --resume\n"


def test_agent_requires_clickhouse_settings(initialised: Path):
    """Missing HERMETIC_CLICKHOUSE_* fails before Claude starts, for new and --resume."""
    new(initialised, [], "q")
    with pytest.raises(HermeticError, match="HERMETIC_CLICKHOUSE_USER is not set"):
        plan(initialised, "Q0001", False, {})
    (initialised / ".claude/worktrees/q0001").mkdir(parents=True)
    with pytest.raises(HermeticError, match="HERMETIC_CLICKHOUSE_PORT"):
        plan(initialised, "Q0001", True, {**CH, "HERMETIC_CLICKHOUSE_PORT": "http"})


def test_agent_name_sets_only_the_session_name(initialised: Path):
    """SPEC 3.3 --name: -n changes, the worktree (-w) stays the lowercase ID."""
    new(initialised, [], "q")
    launch = plan(initialised, "Q0001", False, CH, name="  100th prime  ")
    assert launch.argv[:6] == ["claude", "-w", "q0001", "-n", "Q0001 · 100th prime", "--rc"]
    launch = plan(initialised, "Q0001", False, CH, name="q0001 primes")
    assert launch.argv[4] == "q0001 primes"
    for bad in ("", "-x", "two\nlines"):
        with pytest.raises(HermeticError, match="invalid session name"):
            plan(initialised, "Q0001", False, CH, name=bad)
    (initialised / ".claude/worktrees/q0001").mkdir(parents=True)
    with pytest.raises(HermeticError, match="--name only applies to a new session"):
        plan(initialised, "Q0001", True, CH, name="x")


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("# What is the 100th prime number?\n", "Q0001 · What is the 100th prime number?"),
        ("\n\n## Prices vs. rates\nbody\n", "Q0001 · Prices vs. rates"),
        ("A question without a heading\n", "Q0001 · New Session"),
        ("", "Q0001 · New Session"),
        ("# " + "x" * 80, "Q0001 · " + "x" * 59 + "…"),
    ],
)
def test_default_session_name_from_question(initialised: Path, question: str, expected: str):
    """SPEC 3.3: the default name starts with the ID, then the question's heading if any."""
    new(initialised, [], question)
    assert plan(initialised, "Q0001", False, CH).argv[4] == expected


def test_default_session_name_with_edited_template(initialised: Path):
    from conftest import sh

    (initialised / ".hermetic/CLAUDE.md.template").write_text("{{QUESTION}}\n")
    sh(initialised, "git", "commit", "-qam", "custom template")
    new(initialised, [], "# Title\n")
    assert plan(initialised, "Q0001", False, CH).argv[4] == "Q0001 · New Session"

from pathlib import Path

import pytest

from hermetic.errors import HermeticError
from hermetic.repo import Repo, new_run_id, workspace_id


def test_workspace_id_normalises_and_validates():
    assert workspace_id("q0007") == "Q0007"
    for bad in ("Q1", "Q00001", "X0001", "../Q0001"):
        with pytest.raises(HermeticError):
            workspace_id(bad)


def test_run_id_format():
    for _ in range(50):
        run = new_run_id()
        assert len(run) == 6 and run[0] == "r" and int(run[1:], 16) >= 0


def test_next_workspace_id_is_highest_plus_one(tmp_path: Path):
    repo = Repo(tmp_path)
    assert repo.next_workspace_id() == "Q0001"
    for name in ("Q0001", "Q0007", "notes"):
        (repo.workspaces / name).mkdir(parents=True)
    assert repo.next_workspace_id() == "Q0008"


def test_in_claude_worktree():
    assert Repo(Path("/r/.claude/worktrees/q0001")).in_claude_worktree
    assert not Repo(Path("/r/claude/worktrees")).in_claude_worktree

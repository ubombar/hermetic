"""SPEC 3.6: `hermetic open` finds the running explore server of this repository."""

import os
from pathlib import Path

import pytest
from conftest import sh

from hermetic import explore, git
from hermetic.errors import HermeticError
from hermetic.open import find


@pytest.fixture
def server_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(explore.tempfile, "gettempdir", lambda: str(tmp_path / "tmp"))
    (tmp_path / "tmp/hermetic/Q0001").mkdir(parents=True)
    return tmp_path / "tmp/hermetic/Q0001"


def record(repo: Path, pid: int) -> dict:
    return {
        "url": "http://localhost:1234?access_token=t",
        "notebook_id": "nb-1",
        "pid": pid,
        "notebook": str(repo / ".hermetic/workspaces/Q0001/notebook.py"),
        "git_common_dir": str(git.common_dir(repo)),
    }


def test_open_finds_server_from_main_and_worktree(initialised: Path, server_dir: Path):
    explore.write_server("Q0001", record(initialised, os.getpid()))
    assert not (server_dir / "server.json").stat().st_mode & 0o077
    assert find(initialised, "q0001")["url"] == "http://localhost:1234?access_token=t"
    worktree = initialised / ".claude/worktrees/q0001"
    sh(initialised, "git", "worktree", "add", "-q", "-b", "worktree-q0001", str(worktree))
    assert find(worktree, "Q0001")["notebook_id"] == "nb-1"


def test_open_without_server_fails(initialised: Path, server_dir: Path):
    with pytest.raises(HermeticError, match="no explore server is running for Q0001"):
        find(initialised, "Q0001")
    dead = record(initialised, 2**22 + 12345)  # above any macOS/Linux default pid_max
    explore.write_server("Q0001", dead)
    with pytest.raises(HermeticError, match="no explore server is running"):
        find(initialised, "Q0001")


def test_open_refuses_other_repository(initialised: Path, server_dir: Path, tmp_path: Path):
    other = tmp_path / "other"
    other.mkdir()
    sh(other, "git", "init", "-q")
    explore.write_server("Q0001", record(other, os.getpid()))
    with pytest.raises(HermeticError, match="belongs to another repository"):
        find(initialised, "Q0001")


def test_remove_server_only_removes_own_record(server_dir: Path, initialised: Path):
    explore.write_server("Q0001", record(initialised, 111))
    explore.remove_server("Q0001", 222)
    assert explore.read_server("Q0001") is not None
    explore.remove_server("Q0001", 111)
    assert explore.read_server("Q0001") is None

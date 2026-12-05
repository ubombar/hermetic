"""SPEC 3.1, DoD 1."""

from pathlib import Path

import pytest

from hermetic.errors import HermeticError
from hermetic.init import add_ignores, init


def test_init_creates_layout_and_gitignore(git_repo: Path):
    message = init(git_repo)
    assert message.startswith(f"Initialised hermetic in {git_repo}.\n\nNext steps:\n")
    assert "hermetic agent Q0001" in message and "git merge worktree-q0001" in message
    h = git_repo / ".hermetic"
    assert (h / "workspaces" / ".gitkeep").is_file()
    assert (h / "runs" / ".gitkeep").is_file()
    assert "{{QUESTION_ID}}" in (h / "CLAUDE.md.template").read_text()
    lines = (git_repo / ".gitignore").read_text().splitlines()
    assert ".claude/worktrees/" in lines and "__marimo__/" in lines


def test_second_init_fails(git_repo: Path):
    init(git_repo)
    with pytest.raises(HermeticError, match="already initialised"):
        init(git_repo)


def test_init_outside_git_runs_git_init(tmp_path: Path):
    """SPEC 3.1 step 1: without a repository, init creates one first."""
    folder = tmp_path / "fresh"
    folder.mkdir()
    message = init(folder)
    assert message.startswith("Created a git repository. Initialised hermetic in ")
    assert (folder / ".git").is_dir() and (folder / ".hermetic/workspaces/.gitkeep").is_file()


def test_add_ignores_appends_only_missing(tmp_path: Path):
    path = tmp_path / ".gitignore"
    path.write_text("node_modules/\n__marimo__/")
    add_ignores(path)
    assert path.read_text() == "node_modules/\n__marimo__/\n.claude/worktrees/\n"
    add_ignores(path)
    assert path.read_text() == "node_modules/\n__marimo__/\n.claude/worktrees/\n"

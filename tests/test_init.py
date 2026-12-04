"""SPEC 3.1, DoD 1."""

from pathlib import Path

import pytest

from hermetic.errors import HermeticError
from hermetic.init import add_ignores, init


def test_init_creates_layout_and_gitignore(git_repo: Path):
    assert init(git_repo) == "Initialised. Review and commit .hermetic/ and .gitignore."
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


def test_init_outside_git_fails(tmp_path: Path):
    with pytest.raises(HermeticError, match="not inside a git repository"):
        init(tmp_path)


def test_add_ignores_appends_only_missing(tmp_path: Path):
    path = tmp_path / ".gitignore"
    path.write_text("node_modules/\n__marimo__/")
    add_ignores(path)
    assert path.read_text() == "node_modules/\n__marimo__/\n.claude/worktrees/\n"
    add_ignores(path)
    assert path.read_text() == "node_modules/\n__marimo__/\n.claude/worktrees/\n"

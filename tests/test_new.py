"""SPEC 3.2, DoD 2-4."""

from pathlib import Path

import pytest
from conftest import sh

from hermetic.errors import HermeticError
from hermetic.new import new


def test_new_requires_init(git_repo: Path):
    with pytest.raises(HermeticError, match="not initialised"):
        new(git_repo, [], "")


def test_new_fails_on_dirty_tree(initialised: Path):
    (initialised / "scratch.txt").write_text("x")
    with pytest.raises(HermeticError, match="commit or stash"):
        new(initialised, [], "q")


def test_new_fails_on_unknown_parent(initialised: Path):
    with pytest.raises(HermeticError, match="Q0003 does not exist"):
        new(initialised, ["Q0003"], "q")
    assert not (initialised / ".hermetic/workspaces/Q0001").exists()


def test_new_creates_and_commits_workspaces(initialised: Path):
    assert new(initialised, [], "# Test question\nbody {{PARENTS}}\n") == "Q0001"
    ws = initialised / ".hermetic/workspaces/Q0001"
    claude_md = (ws / "CLAUDE.md").read_text()
    assert "# Test question\nbody {{PARENTS}}\n" in claude_md
    assert "Parents: none" in claude_md
    assert "# Workspace Q0001" in claude_md
    assert '"Q0001"' in (ws / "notebook.py").read_text()
    assert sh(initialised, "git", "status", "--porcelain") == ""
    assert sh(initialised, "git", "log", "-1", "--format=%s") == "hermetic: new workspace Q0001\n"

    assert new(initialised, ["q0001"], "# Second") == "Q0002"
    assert "Parents: Q0001\n" in (initialised / ".hermetic/workspaces/Q0002/CLAUDE.md").read_text()
    assert new(initialised, ["Q0001", "Q0002"], "# Third") == "Q0003"
    third = (initialised / ".hermetic/workspaces/Q0003/CLAUDE.md").read_text()
    assert "Parents: Q0001, Q0002\n" in third


def test_new_uses_edited_template(initialised: Path):
    (initialised / ".hermetic/CLAUDE.md.template").write_text("custom {{QUESTION_ID}}\n")
    sh(initialised, "git", "commit", "-qam", "edit template")
    new(initialised, [], "")
    assert (initialised / ".hermetic/workspaces/Q0001/CLAUDE.md").read_text() == "custom Q0001\n"


def test_new_refuses_inside_claude_worktree(initialised: Path):
    worktree = initialised / ".claude/worktrees/q0001"
    sh(initialised, "git", "worktree", "add", "-q", "-b", "worktree-q0001", str(worktree))
    with pytest.raises(HermeticError, match="main checkout"):
        new(worktree, [], "")

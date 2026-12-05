"""SPEC 3.2, DoD 2-4."""

from pathlib import Path

import pytest
from conftest import sh

from hermetic.errors import HermeticError
from hermetic.new import new, parents_note


def test_new_requires_init(git_repo: Path):
    with pytest.raises(HermeticError, match="not initialised"):
        new(git_repo, [], "t", "c")


def test_new_fails_on_dirty_tree(initialised: Path):
    (initialised / "scratch.txt").write_text("x")
    with pytest.raises(HermeticError, match="commit or stash"):
        new(initialised, [], "t", "c")


def test_new_fails_on_unknown_parent(initialised: Path):
    with pytest.raises(HermeticError, match="Q0003 does not exist"):
        new(initialised, ["Q0003"], "t", "c")
    assert not (initialised / ".hermetic/workspaces/Q0001").exists()


def test_new_creates_and_commits_workspaces(initialised: Path):
    assert new(initialised, [], "  Test question ", "\nbody {{PARENTS}}\n\n") == "Q0001"
    ws = initialised / ".hermetic/workspaces/Q0001"
    claude_md = (ws / "CLAUDE.md").read_text()
    assert claude_md.startswith("# Workspace Q0001\n\n## Your role\n")
    assert claude_md.endswith("\n# Question: Test question\n\nbody {{PARENTS}}\n")
    assert "derived from" not in claude_md
    assert '"Q0001"' in (ws / "notebook.py").read_text()
    assert sh(initialised, "git", "status", "--porcelain") == ""
    assert sh(initialised, "git", "log", "-1", "--format=%s") == "hermetic: new workspace Q0001\n"

    assert new(initialised, ["q0001"], "Second", "c") == "Q0002"
    second = (initialised / ".hermetic/workspaces/Q0002/CLAUDE.md").read_text()
    assert second.endswith(
        "# Question: Second\n\nThis question is derived from the work on Q0001.\n\nc\n"
    )
    assert new(initialised, ["Q0001", "Q0002", "Q0001"], "Third", "c") == "Q0003"
    third = (initialised / ".hermetic/workspaces/Q0003/CLAUDE.md").read_text()
    assert "derived from the work on Q0001 and Q0002.\n" in third
    assert parents_note(["Q0001", "Q0002", "Q0003"]) == (
        "This question is derived from the work on Q0001, Q0002 and Q0003.\n\n"
    )
    assert "worktree-q0003" in third and "{{" not in third


@pytest.mark.parametrize(
    ("title", "content", "message"),
    [
        ("t", "", "content is empty"),
        ("t", " \n\n", "content is empty"),
        ("", "c", "title must be one non-empty line"),
        ("two\nlines", "c", "title must be one non-empty line"),
    ],
)
def test_new_rejects_bad_input(initialised: Path, title: str, content: str, message: str):
    """SPEC 3.2: a one-line title and non-empty content are required."""
    with pytest.raises(HermeticError, match=message):
        new(initialised, [], title, content)
    assert not (initialised / ".hermetic/workspaces/Q0001").exists()


def test_new_uses_edited_template(initialised: Path):
    (initialised / ".hermetic/CLAUDE.md.template").write_text("custom {{QUESTION_ID}}\n")
    sh(initialised, "git", "commit", "-qam", "edit template")
    new(initialised, [], "t", "c")
    assert (initialised / ".hermetic/workspaces/Q0001/CLAUDE.md").read_text() == "custom Q0001\n"


def test_new_refuses_inside_claude_worktree(initialised: Path):
    worktree = initialised / ".claude/worktrees/q0001"
    sh(initialised, "git", "worktree", "add", "-q", "-b", "worktree-q0001", str(worktree))
    with pytest.raises(HermeticError, match="main checkout"):
        new(worktree, [], "t", "c")

"""SPEC 3.1, DoD 1."""

from pathlib import Path

import pytest

from hermetic import __version__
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
    assert (git_repo / ".hermetic.yml").read_text().endswith(f'hermetic_version: "{__version__}"\n')
    lines = (git_repo / ".gitignore").read_text().splitlines()
    assert ".claude/worktrees/" in lines and "__marimo__/" in lines
    assert ".hermetic/workspaces/*/notebook.lock" in lines  # SPEC 3.1 step 5, 3.4


def test_second_init_fails(git_repo: Path):
    init(git_repo)
    with pytest.raises(HermeticError, match="already initialised"):
        init(git_repo)


def test_init_adds_hermetic_yml_to_an_older_repository(git_repo: Path):
    """SPEC 3.1: a repository set up before .hermetic.yml existed only gets that file."""
    init(git_repo)
    (git_repo / ".hermetic.yml").unlink()
    assert init(git_repo) == (
        f"Already initialised; wrote .hermetic.yml (hermetic {__version__}): commit it."
    )
    assert (git_repo / ".hermetic.yml").is_file()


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
    expected = (
        "node_modules/\n__marimo__/\n.claude/worktrees/\n.hermetic/workspaces/*/notebook.lock\n"
    )
    assert path.read_text() == expected
    add_ignores(path)
    assert path.read_text() == expected


def test_init_writes_the_coordinator_skill(git_repo: Path):
    """SPEC 3.1 step 4: the coordinator skill, only researcher-invoked."""
    init(git_repo)
    text = (git_repo / ".claude/skills/hermetic-coordinator/SKILL.md").read_text()
    assert text.startswith("---\nname: hermetic-coordinator\n")
    assert "disable-model-invocation: true" in text
    assert "{{QUESTION_ID}}" in text  # copied as is, not rendered


def test_init_keeps_an_existing_coordinator_skill(git_repo: Path):
    """SPEC 3.1 step 4: an existing skill is left alone."""
    skill = git_repo / ".claude/skills/hermetic-coordinator/SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("mine\n")
    init(git_repo)
    assert skill.read_text() == "mine\n"

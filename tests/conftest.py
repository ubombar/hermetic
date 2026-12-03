"""Shared fixtures: projects in temporary directories, never in the repository."""

import os
from pathlib import Path

import pytest

from hermetic import commands
from hermetic.meta import Meta, write_meta
from hermetic.project import Project


def make_ctx(cwd: Path, **extra: str) -> commands.Context:
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMETIC_")}
    env.update(extra)
    return commands.Context(cwd=cwd, env=env)


def agent_ctx(project: Project, task: str, cwd: Path | None = None) -> commands.Context:
    return make_ctx(
        cwd or project.workspace(task), HERMETIC_TASK=task, HERMETIC_ROOT=str(project.root)
    )


@pytest.fixture
def root(tmp_path: Path) -> Path:
    path = tmp_path / "proj"
    path.mkdir()
    return path


@pytest.fixture
def project(root: Path) -> Project:
    commands.init(make_ctx(root))
    return Project(root.resolve())


@pytest.fixture
def ctx(project: Project) -> commands.Context:
    return make_ctx(project.root)


def fake_task(project: Project, name: str, status: str = "working", shared: bool | None = None):
    """A task folder with a workspace and meta.yml, without running uv or git."""
    project.workspace(name).mkdir(parents=True)
    write_meta(
        project.meta_file(name),
        Meta(task=name, created="2026-12-03T00:00:00Z", status=status, shared=shared),
    )


def write_workspace(project: Project, task: str, main_py: str, manifest: str) -> None:
    ws = project.workspace(task)
    (ws / "main.py").write_text(main_py)
    (ws / "manifest.yml").write_text(manifest)


def run(ctx: commands.Context, task: str | None):
    lines: list[str] = []
    outcome = commands.run_task(ctx, task, lines.append)
    return outcome, "".join(lines)

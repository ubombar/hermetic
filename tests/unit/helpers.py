"""Helpers for tests that need real git repositories and task directories."""

import os
import subprocess
from pathlib import Path

from hermetic.paths import Project
from hermetic.tasks import workspace_template

GIT_ENV = {
    **{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "test",
    "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "test",
    "GIT_COMMITTER_EMAIL": "test@example.invalid",
}

ROOT_LOCK = """\
version = 1
revision = 3
requires-python = ">=3.13"

[[package]]
name = "{task}"
version = "0.1.0"
source = {{ virtual = "." }}
"""


def git(repo: Path, *args: str, check: bool = True) -> str:
    """Run git in `repo` (test code only) with an isolated configuration."""
    result = subprocess.run(
        ["git", "-C", str(repo), *args], env=GIT_ENV, capture_output=True, text=True, check=False
    )
    if check and result.returncode != 0:
        raise AssertionError(f"git {args} failed: {result.stderr}")
    return result.stdout.strip()


def write_template(workspace: Path, task: str = "demo") -> None:
    """Write the workspace template plus a minimal uv.lock (as `task create` will)."""
    for name, text in workspace_template(task).items():
        (workspace / name).write_text(text)
    (workspace / "uv.lock").write_text(ROOT_LOCK.format(task=task))


def make_repo(path: Path, task: str = "demo") -> Path:
    """A git repository containing the workspace template as its first commit."""
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q", "-b", "main")
    write_template(path, task)
    commit_all(path, "Initial workspace")
    return path


def commit_all(repo: Path, message: str) -> str:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def make_task(project: Project, task: str = "demo") -> None:
    """The task directories of FR-TASK-2 (task create comes in phase 3)."""
    for d in ("workspace", "claude", "submissions"):
        (project.task_dir(task) / d).mkdir(parents=True, exist_ok=True)
    for st in ("waiting", "accepted", "rejected"):
        project.state_root(task, st).mkdir(parents=True, exist_ok=True)

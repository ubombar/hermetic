"""Project and task management. Phase 1: `init` (FR-INIT-1 to FR-INIT-3) and templates."""

import os
import stat
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

from hermetic import gitops
from hermetic.errors import HermeticError
from hermetic.fsutil import atomic_write_text, fsync_dir
from hermetic.names import validate_task
from hermetic.paths import CONFIG_NAME, SECRETS_NAME, STATE_NAME, Project

TASK_PLACEHOLDER = "__TASK__"
CLAUDE_MD_TEMPLATE = "research_context.md"
# Workspace template files: name in the package -> name in the workspace.
WORKSPACE_FILES = {
    "main.py": "main.py",
    "manifest.yml": "manifest.yml",
    "pyproject.toml": "pyproject.toml",
    "python-version": ".python-version",
    "gitignore": ".gitignore",
}
# .gitignore entries written by init, with equivalent spellings that count as present.
GITIGNORE_ENTRIES = {
    f"{STATE_NAME}/": {f"{STATE_NAME}/", STATE_NAME, f"/{STATE_NAME}/", f"/{STATE_NAME}"},
    SECRETS_NAME: {SECRETS_NAME, f"/{SECRETS_NAME}"},
}


def read_template(name: str, task: str | None = None) -> str:
    """Return a template from `hermetic/templates/`, with the task name substituted."""
    text = resources.files("hermetic").joinpath("templates", *name.split("/")).read_text("utf-8")
    if task is not None:
        text = text.replace(TASK_PLACEHOLDER, validate_task(task))
    return text


def workspace_template(task: str) -> dict[str, str]:
    """The workspace template files (workspace name -> content) for `task` (README 6.6)."""
    return {dst: read_template(f"workspace/{src}", task) for src, dst in WORKSPACE_FILES.items()}


def claude_md_template(task: str) -> str:
    """The `CLAUDE.md` research context template for `task` (README 6.6)."""
    return read_template(CLAUDE_MD_TEMPLATE, task)


@dataclass
class InitResult:
    """What `init_project` created; empty lists mean nothing had to be done."""

    created: list[str] = field(default_factory=list)
    gitignore_added: list[str] = field(default_factory=list)


def _create_file(path: Path, text: str, mode: int) -> bool:
    """Create `path` exclusively; return False if anything already exists there."""
    if path.is_symlink() or path.exists():
        return False
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    Path(path).chmod(mode)
    return True


def _make_dir(path: Path) -> bool:
    if path.is_symlink() or (path.exists() and not path.is_dir()):
        raise HermeticError(
            f"{path} exists and is not a directory", hint="move it away and run init again"
        )
    if path.is_dir():
        return False
    path.mkdir()
    return True


def _update_gitignore(path: Path) -> list[str]:
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise HermeticError(f"{path} is not a regular file", hint="fix it and run init again")
    text = path.read_text("utf-8") if path.exists() else ""
    present = {line.strip() for line in text.splitlines()}
    missing = [entry for entry, forms in GITIGNORE_ENTRIES.items() if not present & forms]
    if missing:
        if text and not text.endswith("\n"):
            text += "\n"
        mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o644
        atomic_write_text(path, text + "".join(f"{entry}\n" for entry in missing), mode)
    return missing


def init_project(root: Path) -> InitResult:
    """Create the configuration templates, the `.hermetic/` layout and `.gitignore` entries.

    Idempotent: existing files are never overwritten (FR-INIT-1, FR-INIT-2, FR-INIT-3).
    """
    project = Project(Path(root).absolute())
    result = InitResult()
    if _create_file(project.config_file, read_template("hermetic.yml"), 0o644):
        result.created.append(CONFIG_NAME)
    if _create_file(project.secrets_file, read_template("secrets.env"), 0o600):
        result.created.append(SECRETS_NAME)
    for directory in (
        project.state_dir,
        project.history,
        project.history_tasks,
        project.tasks_dir,
    ):
        if _make_dir(directory):
            result.created.append(str(directory.relative_to(project.root)) + "/")
    if not project.mirror.is_dir():
        if project.mirror.is_symlink() or project.mirror.exists():
            raise HermeticError(f"{project.mirror} exists and is not a directory")
        gitops.init_mirror(project.mirror)
        result.created.append(str(project.mirror.relative_to(project.root)) + "/")
    fsync_dir(project.state_dir)
    result.gitignore_added = _update_gitignore(project.gitignore)
    return result

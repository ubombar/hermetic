"""The project root and every path under `.hermetic/`. The only module that builds these paths."""

import fcntl
import os
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from hermetic.errors import HermeticError
from hermetic.names import is_task_name, validate_task_name

CONFIG_NAME = ".hermetic.yml"
STATE_NAME = ".hermetic"
ENV_TASK = "HERMETIC_TASK"
ENV_ROOT = "HERMETIC_ROOT"
ENV_DB = "HERMETIC_DB"


@dataclass(frozen=True)
class Project:
    root: Path

    # Project-level paths.
    @property
    def config_file(self) -> Path:
        return self.root / CONFIG_NAME

    @property
    def state_dir(self) -> Path:
        return self.root / STATE_NAME

    @property
    def docs_dir(self) -> Path:
        return self.state_dir / "docs"

    @property
    def tasks_dir(self) -> Path:
        return self.state_dir / "tasks"

    @property
    def coordinator_file(self) -> Path:
        return self.state_dir / "COORDINATOR.md"

    @property
    def lock_file(self) -> Path:
        return self.state_dir / "lock"

    @property
    def root_claude_md(self) -> Path:
        return self.root / "CLAUDE.md"

    # Task-level paths.
    def task_dir(self, task: str) -> Path:
        return self.tasks_dir / validate_task_name(task)

    def workspace(self, task: str) -> Path:
        return self.task_dir(task) / "workspace"

    def meta_file(self, task: str) -> Path:
        return self.task_dir(task) / "meta.yml"

    def settings_file(self, task: str) -> Path:
        """Claude Code project settings in the workspace; Hermetic owns only its `env` keys."""
        return self.workspace(task) / ".claude" / "settings.json"

    def code_dir(self, task: str) -> Path:
        return self.task_dir(task) / "code"

    def artifacts_dir(self, task: str) -> Path:
        return self.task_dir(task) / "artifacts"

    def run_log(self, task: str) -> Path:
        return self.task_dir(task) / "run.log"

    # Links inside a workspace.
    def workspace_docs_link(self, task: str) -> Path:
        return self.workspace(task) / ".docs"

    def workspace_tasks_dir(self, task: str) -> Path:
        return self.workspace(task) / ".tasks"

    def workspace_task_link(self, task: str, other: str) -> Path:
        return self.workspace_tasks_dir(task) / validate_task_name(other)

    def task_exists(self, task: str) -> bool:
        return self.meta_file(task).is_file()

    def task_names(self) -> list[str]:
        """Names of all tasks (folders with a `meta.yml`), sorted."""
        if not self.tasks_dir.is_dir():
            return []
        return sorted(
            p.name
            for p in self.tasks_dir.iterdir()
            if is_task_name(p.name) and (p / "meta.yml").is_file()
        )

    def require_task(self, task: str) -> str:
        validate_task_name(task)
        if not self.task_exists(task):
            raise HermeticError(
                f"no task named {task!r}",
                hint="run 'hermetic status' to list tasks or 'hermetic new <task>' to create one",
            )
        return task

    @contextmanager
    def lock(
        self, holder: str = "hermetic", on_wait: Callable[[str], None] | None = None
    ) -> Iterator[None]:
        """Hold an exclusive lock on `.hermetic/lock` (SR-4).

        If another command holds it, `on_wait` is called with that command's description
        (written into the lock file by its holder) before blocking.
        """
        fd = os.open(self.lock_file, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o644)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                if on_wait is not None:
                    on_wait(_read_holder(fd))
                fcntl.flock(fd, fcntl.LOCK_EX)
            os.ftruncate(fd, 0)
            os.pwrite(fd, f"{holder} (pid {os.getpid()})\n".encode(), 0)
            try:
                yield
            finally:
                os.ftruncate(fd, 0)
                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)

    def lock_is_held(self) -> bool:
        """Whether some process currently holds the project lock."""
        try:
            fd = os.open(self.lock_file, os.O_RDONLY | os.O_NOFOLLOW)
        except FileNotFoundError:
            return False
        except OSError:
            return True  # cannot tell; never claim that a live run was interrupted
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        else:
            fcntl.flock(fd, fcntl.LOCK_UN)
            return False
        finally:
            os.close(fd)


def _read_holder(fd: int) -> str:
    text = os.pread(fd, 200, 0).decode(errors="replace").strip()
    return text or "unknown command"


def is_project_root(path: Path) -> bool:
    return (path / CONFIG_NAME).is_file() and (path / STATE_NAME).is_dir()


def find_project(cwd: Path, env: Mapping[str, str]) -> Project:
    """Find the project (FR-INIT-3, FR-AG-1).

    In a task session (`HERMETIC_TASK` set) the root is `HERMETIC_ROOT`; otherwise the
    working directory and its parents are searched for `.hermetic.yml` and `.hermetic/`.
    """
    if env.get(ENV_TASK):
        root_value = env.get(ENV_ROOT)
        if not root_value:
            raise HermeticError(
                f"{ENV_TASK} is set but {ENV_ROOT} is not",
                hint="task sessions get both from the env block of the workspace's "
                ".claude/settings.json, which 'hermetic new' writes",
            )
        root = Path(root_value)
        if not is_project_root(root):
            raise HermeticError(
                f"{ENV_ROOT}={root_value} is not a Hermetic project",
                hint="fix the env block of the workspace's .claude/settings.json "
                "(written by 'hermetic new')",
            )
        return Project(root.resolve())
    start = cwd.resolve()
    for candidate in (start, *start.parents):
        if is_project_root(candidate):
            return Project(candidate)
    raise HermeticError(
        f"no Hermetic project found in {start} or its parents",
        hint="run 'hermetic init' in the project root first, or cd into the project",
    )

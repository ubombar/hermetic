"""Refreshing `.docs`, `.tasks/` links and the environment file of non-frozen tasks (FR-LINK-1)."""

import os
import stat
from pathlib import Path

from hermetic.config import Config
from hermetic.fsutil import remove_tree
from hermetic.meta import ACCEPTED, Meta, read_meta
from hermetic.project import Project
from hermetic.settings import write_settings


def shared_tasks(metas: dict[str, Meta]) -> list[str]:
    return sorted(t for t, m in metas.items() if m.status == ACCEPTED and m.shared)


def _is_real_dir(path: Path) -> bool:
    try:
        return stat.S_ISDIR(os.lstat(path).st_mode)
    except FileNotFoundError:
        return False


def _ensure_link(link: Path, target: Path) -> None:
    """Make `link` a symbolic link to `target`, written relative to the link's folder."""
    wanted = os.path.relpath(target, link.parent)
    if os.path.islink(link) and os.readlink(link) == wanted:
        return
    remove_tree(link)
    os.symlink(wanted, link)


def refresh_workspace(project: Project, task: str, shared: list[str]) -> None:
    project.workspace(task).mkdir(parents=True, exist_ok=True)
    _ensure_link(project.workspace_docs_link(task), project.docs_dir)
    tasks_dir = project.workspace_tasks_dir(task)
    if not _is_real_dir(tasks_dir):
        remove_tree(tasks_dir)  # a link or file in place of the folder: replace it
        tasks_dir.mkdir()
    wanted = {t for t in shared if t != task}
    for entry in tasks_dir.iterdir():
        if entry.name not in wanted:
            remove_tree(entry)
    for other in sorted(wanted):
        _ensure_link(project.workspace_task_link(task, other), project.task_dir(other))


def refresh(project: Project, config: Config) -> None:
    """Update links and the environment file of every task that is not frozen."""
    metas = {t: read_meta(project.meta_file(t)) for t in project.task_names()}
    shared = shared_tasks(metas)
    for task, meta in metas.items():
        if meta.frozen:
            continue
        refresh_workspace(project, task, shared)
        write_settings(project, task)

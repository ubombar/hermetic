"""Refreshing `.docs` and `.tasks/` links and settings files of non-frozen tasks (FR-LINK-1)."""

import os
from pathlib import Path

from hermetic.config import Config
from hermetic.fsutil import remove_tree
from hermetic.meta import ACCEPTED, Meta, read_meta
from hermetic.project import Project
from hermetic.settings import write_settings


def shared_tasks(metas: dict[str, Meta]) -> list[str]:
    return sorted(t for t, m in metas.items() if m.status == ACCEPTED and m.shared)


def _ensure_link(link: Path, target: Path) -> None:
    """Make `link` a symbolic link to `target`, written relative to the link's folder."""
    wanted = os.path.relpath(target, link.parent)
    if link.is_symlink() and os.readlink(link) == wanted:
        return
    remove_tree(link)
    os.symlink(wanted, link)


def refresh_workspace(project: Project, task: str, shared: list[str]) -> None:
    project.workspace(task).mkdir(parents=True, exist_ok=True)
    _ensure_link(project.workspace_docs_link(task), project.docs_dir)
    tasks_dir = project.workspace_tasks_dir(task)
    if tasks_dir.is_symlink() or (os.path.lexists(tasks_dir) and not tasks_dir.is_dir()):
        remove_tree(tasks_dir)
    tasks_dir.mkdir(exist_ok=True)
    wanted = {t for t in shared if t != task}
    for entry in tasks_dir.iterdir():
        if entry.name not in wanted:
            remove_tree(entry)
    for other in sorted(wanted):
        _ensure_link(project.workspace_task_link(task, other), project.task_dir(other))


def refresh(project: Project, config: Config) -> None:
    """Update links and settings of every task that is not frozen."""
    metas = {t: read_meta(project.meta_file(t)) for t in project.task_names()}
    shared = shared_tasks(metas)
    for task, meta in metas.items():
        if meta.frozen:
            continue
        refresh_workspace(project, task, shared)
        write_settings(project, task, config)

"""The task's environment, written to `workspace/.claude/settings.json` (DESIGN 5, FR-AG-3).

Hermetic does not start or configure Claude Code sessions. It only gives a session whose
working folder is the workspace the task's environment variables, through the `env` block
that Claude Code reads from the folder's `.claude/settings.json`. Every other key in that
file is left as it is.
"""

import json
from typing import Any

from hermetic.errors import HermeticError
from hermetic.fsutil import atomic_write_text
from hermetic.project import ENV_DB, ENV_ROOT, ENV_TASK, Project


def task_env(project: Project, task: str) -> dict[str, str]:
    return {
        ENV_TASK: task,
        ENV_ROOT: str(project.root),
        ENV_DB: f"test__{task}",
    }


def build_settings(
    project: Project, task: str, existing: dict[str, Any] | None = None
) -> dict[str, Any]:
    """`existing` with the task's variables set in its `env` block."""
    settings = dict(existing or {})
    env = settings.get("env")
    settings["env"] = {**(env if isinstance(env, dict) else {}), **task_env(project, task)}
    return settings


def write_settings(project: Project, task: str) -> None:
    path = project.settings_file(task)
    existing: Any = {}
    if path.is_file():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise HermeticError(
                f"{path} is not valid JSON: {exc}", hint="fix or delete the file"
            ) from exc
        if not isinstance(existing, dict):
            raise HermeticError(f"{path} must be a JSON object", hint="fix or delete the file")
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, json.dumps(build_settings(project, task, existing), indent=2) + "\n")

"""Generation of a task's `claude-settings.json` (DESIGN 5, FR-AG-3)."""

import json
import os
from typing import Any

from hermetic.config import Config
from hermetic.fsutil import atomic_write_text
from hermetic.project import Project

AGENT_COMMANDS = ("hermetic run", "hermetic fail")


def rule_path(path: str) -> str:
    """An absolute path as written in permission rules: '//' then the path without its '/'."""
    return "//" + path.lstrip("/")


def build_settings(project: Project, task: str, config: Config) -> dict[str, Any]:
    w = rule_path(os.path.realpath(project.workspace(task)))
    h = rule_path(os.path.realpath(project.state_dir))
    r = rule_path(os.path.realpath(project.root))
    others = [t for t in project.task_names() if t != task]
    own = f"{h}/tasks/{task}"
    return {
        "sandbox": {
            "enabled": True,
            "failIfUnavailable": True,
            "autoAllowBashIfSandboxed": True,
            "allowUnsandboxedCommands": False,
            "excludedCommands": [f"{c}:*" for c in AGENT_COMMANDS],
            "network": {"allowedDomains": list(config.allowed_domains)},
        },
        "permissions": {
            "defaultMode": "acceptEdits",
            "allow": [
                f"Read({h}/tasks/**)",
                f"Read({h}/docs/**)",
                "Bash(hermetic run:*)",
                "Bash(hermetic fail:*)",
                "Bash(hermetic status:*)",
            ],
            "deny": [
                f"Edit({w}/.claude/**)",
                f"Edit({w}/.tasks/**)",
                f"Edit({w}/.docs/**)",
                f"Edit({h}/docs/**)",
                f"Edit({r}/CLAUDE.md)",
                f"Edit({r}/.hermetic.yml)",
                f"Edit({h}/COORDINATOR.md)",
                f"Edit({h}/lock)",
                *(f"Edit({h}/tasks/{other}/**)" for other in others),
                f"Edit({own}/meta.yml)",
                f"Edit({own}/claude-settings.json)",
                f"Edit({own}/code/**)",
                f"Edit({own}/artifacts/**)",
                f"Edit({own}/run.log)",
            ],
        },
    }


def write_settings(project: Project, task: str, config: Config) -> None:
    text = json.dumps(build_settings(project, task, config), indent=2) + "\n"
    atomic_write_text(project.settings_file(task), text)

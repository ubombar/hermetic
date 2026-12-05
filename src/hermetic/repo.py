"""The research repo: layout under `.hermetic/`, and workspace and run IDs."""

import os
import re
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from hermetic import git
from hermetic.errors import HermeticError

WORKSPACE_ID = re.compile(r"^Q\d{4}$")
LINK = "workspace"  # the agent's link to its workspace folder, at the worktree root


def workspace_id(value: str) -> str:
    """Normalise and validate a workspace ID (`q1` is not accepted, `q0001` is)."""
    upper = value.strip().upper()
    if not WORKSPACE_ID.match(upper):
        raise HermeticError(
            f"invalid workspace ID {value!r}: use Q followed by 4 digits, e.g. Q0001"
        )
    return upper


def new_run_id() -> str:
    return "r" + secrets.token_hex(3)[:5]


@dataclass(frozen=True)
class Repo:
    root: Path

    @classmethod
    def find(cls, cwd: Path) -> "Repo":
        return cls(git.toplevel(cwd))

    @property
    def hermetic(self) -> Path:
        return self.root / ".hermetic"

    @property
    def config(self) -> Path:
        return self.root / ".hermetic.yml"

    @property
    def template(self) -> Path:
        return self.hermetic / "CLAUDE.md.template"

    @property
    def workspaces(self) -> Path:
        return self.hermetic / "workspaces"

    @property
    def runs(self) -> Path:
        return self.hermetic / "runs"

    @property
    def in_claude_worktree(self) -> bool:
        parts = self.root.parts
        return any(parts[i : i + 2] == (".claude", "worktrees") for i in range(len(parts) - 1))

    def require_init(self) -> None:
        if not self.hermetic.is_dir():
            raise HermeticError("not initialised: run `hermetic init` and commit .hermetic/")

    def workspace(self, ws: str) -> Path:
        return self.workspaces / ws

    def notebook(self, ws: str) -> Path:
        return self.workspace(ws) / "notebook.py"

    def require_notebook(self, ws: str) -> Path:
        path = self.notebook(ws)
        if not path.is_file():
            raise HermeticError(
                f"no notebook for {ws} at {path.relative_to(self.root)}: "
                "check the ID with `ls .hermetic/workspaces`"
            )
        return path

    def worktree(self, ws: str) -> Path:
        return self.root / ".claude" / "worktrees" / ws.lower()

    def link_target(self) -> str | None:
        """The workspace ID the `workspace` link at the root points to, if there is one."""
        link = self.root / LINK
        if not link.is_symlink():
            return None
        target = Path(os.readlink(link))
        if target.parent.as_posix() == ".hermetic/workspaces" and WORKSPACE_ID.match(target.name):
            return target.name
        return None

    def existing_workspaces(self) -> list[str]:
        if not self.workspaces.is_dir():
            return []
        return sorted(
            p.name for p in self.workspaces.iterdir() if p.is_dir() and WORKSPACE_ID.match(p.name)
        )

    def next_workspace_id(self) -> str:
        existing = self.existing_workspaces()
        number = int(existing[-1][1:]) + 1 if existing else 1
        if number > 9999:
            raise HermeticError("workspace IDs are exhausted (Q9999 exists)")
        return f"Q{number:04d}"

    def run_dir(self, ws: str, run: str) -> Path:
        return self.runs / ws / run

    def relative(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()


def agent_question(cwd: Path, env: Mapping[str, str]) -> str | None:
    """The workspace ID when hermetic runs inside an agent's worktree (SPEC 3.9), else None.

    Signals, in order: `HERMETIC_QUESTION` (set by `hermetic agent` for the whole session),
    the `workspace` link at the repo root, a checkout under `.claude/worktrees/<id>`.
    """
    value = env.get("HERMETIC_QUESTION", "").strip().upper()
    if WORKSPACE_ID.match(value):
        return value
    try:
        repo = Repo.find(cwd)
    except HermeticError:
        return None
    linked = repo.link_target()
    if linked:
        return linked
    name = repo.root.name.upper()
    if repo.in_claude_worktree and WORKSPACE_ID.match(name):
        return name
    return None

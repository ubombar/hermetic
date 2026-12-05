"""`notebook.lock`: the record of a running notebook kernel (SPEC 3.10).

The lock lives next to the notebook, `.hermetic/workspaces/<ID>/notebook.lock`, in whichever
checkout started the kernel (the main checkout or an agent's worktree). It is ignored by git
(`hermetic init` adds the pattern) because it holds the access token; mode 0600.

It records fixed facts only. Anything that changes (cells, their status) is read live. A lock
whose process is gone is stale: readers treat it as absent and `nb start` replaces it.
"""

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path

from hermetic.errors import HermeticError

NAME = "notebook.lock"
GITIGNORE = ".hermetic/workspaces/*/notebook.lock"
FORMAT = 1


@dataclass(frozen=True)
class Lock:
    question: str  # workspace ID, e.g. "Q0005"
    url: str  # server URL with ?access_token=...
    notebook_id: str  # marimo's ID for `pair execute --notebook`
    pid: int  # the hermetic process that owns the kernel; SIGTERM stops it (`nb stop`)
    port: int
    notebook: str  # absolute path of notebook.py
    checkout: str  # absolute path of the checkout (repo root or worktree) that started it
    out: str  # absolute path of HERMETIC_OUT for this kernel (artifacts, saved images)
    started_at: str  # UTC ISO 8601
    hermetic_version: str
    format: int = FORMAT


def path(workspace: Path) -> Path:
    return workspace / NAME


def alive(pid: int) -> bool:
    if pid <= 0:  # os.kill(0, ...) would signal our own process group
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def write(workspace: Path, lock: Lock) -> Path:
    """Write atomically, readable only by the user (it holds the access token)."""
    target = path(workspace)
    tmp = target.with_name(NAME + ".tmp")
    tmp.write_text(json.dumps(asdict(lock), indent=2) + "\n", encoding="utf-8")
    tmp.chmod(0o600)
    tmp.replace(target)
    return target


def read(workspace: Path) -> Lock | None:
    """The live lock of this workspace folder, or None (missing, unreadable or stale)."""
    try:
        data = json.loads(path(workspace).read_text(encoding="utf-8"))
        lock = Lock(**data)
    except (OSError, ValueError, TypeError):
        return None
    return lock if alive(lock.pid) else None


def remove(workspace: Path, pid: int) -> None:
    """Remove the lock, unless another kernel has replaced it since."""
    current = path(workspace)
    try:
        data = json.loads(current.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if data.get("pid") == pid:
        current.unlink(missing_ok=True)


def require(workspace: Path, ws: str) -> Lock:
    found = read(workspace)
    if found is None:
        raise HermeticError(
            f"the notebook of {ws} is not running: start it with `hermetic nb start`"
        )
    return found


def find_all(root: Path) -> list[Lock]:
    """Live locks of a repository: its main checkout and every `.claude/worktrees/*`."""
    checkouts = [root, *sorted((root / ".claude" / "worktrees").glob("*"))]
    found = []
    for checkout in checkouts:
        for workspace in sorted((checkout / ".hermetic" / "workspaces").glob("Q*")):
            live = read(workspace)
            if live is not None:
                found.append(live)
    return found

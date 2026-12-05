"""`hermetic ps [-a]`: a table of questions, like `docker ps` (SPEC 3.6)."""

import subprocess
from dataclasses import dataclass
from pathlib import Path

from hermetic import git
from hermetic.agent import question_title
from hermetic.finish import latest_run
from hermetic.nb import lock
from hermetic.nb.lifecycle import cell_count
from hermetic.repo import Repo

TITLE_LENGTH = 40
COLUMNS = ("ID", "TITLE", "STATE", "NOTEBOOK", "LATEST RUN")


@dataclass(frozen=True)
class Row:
    id: str
    title: str
    state: str  # new, working, finished, merged
    notebook: str  # "running · <N> cells" or "-"
    latest_run: str  # "<run> <status>" or "-"


def main_checkout(cwd: Path) -> Repo:
    """The main checkout, also when called from one of its worktrees."""
    common = git.common_dir(cwd)
    return Repo(common.parent) if common.name == ".git" else Repo.find(cwd)


def title(repo: Repo, ws: str) -> str:
    try:
        text = (repo.workspace(ws) / "CLAUDE.md").read_text(encoding="utf-8")
    except OSError:
        return "-"
    found = question_title(text)
    if not found:
        return "-"
    if len(found) > TITLE_LENGTH:
        found = found[: TITLE_LENGTH - 1].rstrip() + "…"
    return found


def _is_ancestor(root: Path, commit: str, of: str) -> bool:
    result = subprocess.run(
        ["git", "merge-base", "--is-ancestor", commit, of], cwd=root, capture_output=True
    )
    return result.returncode == 0


def state(repo: Repo, ws: str) -> str:
    """`merged` or `finished` when branch worktree-<id> ends with the finish commit, else
    `working` with a worktree, else `new`."""
    branch = f"worktree-{ws.lower()}"
    if git.branch_exists(repo.root, branch):
        subject = git.git(repo.root, "log", "-1", "--format=%s", branch).strip()
        if subject == f"hermetic: finish {ws}":
            return "merged" if _is_ancestor(repo.root, branch, "HEAD") else "finished"
    return "working" if repo.worktree(ws).is_dir() else "new"


def run_text(repo: Repo, ws: str) -> str:
    """The latest run, in the worktree if there is one (that is where the agent runs)."""
    worktree = repo.worktree(ws)
    record = latest_run(Repo(worktree) if worktree.is_dir() else repo, ws)
    if record is None:
        return "-"
    return f"{record.get('run', '?')} {record.get('status', '?')}"


def ps(cwd: Path, all_: bool = False) -> list[Row]:
    """One row per question; without `all_`, only those with a worktree or a live notebook."""
    repo = main_checkout(cwd)
    repo.require_init()
    live = {}
    for found in lock.find_all(repo.root):
        live.setdefault(found.question, found)  # main checkout first, then worktrees
    rows = []
    for ws in repo.existing_workspaces():
        running = live.get(ws)
        if not all_ and running is None and not repo.worktree(ws).is_dir():
            continue
        notebook = "-"
        if running is not None:
            try:
                notebook = f"running · {cell_count(Path(running.notebook))} cells"
            except OSError:
                notebook = "running"
        rows.append(Row(ws, title(repo, ws), state(repo, ws), notebook, run_text(repo, ws)))
    return rows


def table(rows: list[Row]) -> str:
    """The rows as aligned columns under a header, as `docker ps` prints them."""
    cells = [COLUMNS, *[(r.id, r.title, r.state, r.notebook, r.latest_run) for r in rows]]
    widths = [max(len(row[i]) for row in cells) for i in range(len(COLUMNS))]
    return "\n".join(
        "   ".join(value.ljust(width) for value, width in zip(row, widths, strict=True)).rstrip()
        for row in cells
    )

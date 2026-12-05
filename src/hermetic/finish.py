"""`hermetic finish`: the agent hands its work over to the human (SPEC 3.7)."""

import json
from dataclasses import dataclass
from pathlib import Path

from hermetic import git
from hermetic.errors import HermeticError
from hermetic.explore import own_server
from hermetic.repo import Repo, workspace_id


@dataclass(frozen=True)
class Finished:
    ws: str
    ref: str
    commit: str


def latest_run(repo: Repo, ws: str) -> dict | None:
    """The run of this workspace that started last, by `started_at` in its run.json."""
    records = []
    for path in (repo.runs / ws).glob("*/run.json"):
        try:
            records.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return max(records, key=lambda r: (r.get("started_at", ""), r.get("run", "")), default=None)


def finish(cwd: Path, ws: str) -> Finished:
    ws = workspace_id(ws)
    repo = Repo.find(cwd)
    repo.require_notebook(ws)
    server = own_server(repo.root, ws)
    if server is not None:
        raise HermeticError(
            f"the explore server for {ws} is still running: stop it with "
            "`hermetic explore --stop`, then run `hermetic finish` again"
        )
    if git.dirty_paths(repo.root):
        raise HermeticError(
            "the working tree has uncommitted changes: commit them (git add -A && git commit), "
            "then run `hermetic finish` again"
        )
    record = latest_run(repo, ws)
    if record is None:
        raise HermeticError(f"{ws} has no run yet: run `hermetic run`, commit it, then finish")
    ref = record.get("ref", "?")
    if record.get("status") != "success":
        what = record.get("error") or f"status {record.get('status')!r}"
        raise HermeticError(
            f"the latest run {ref} did not succeed ({what}): if the notebook failed, fix it, "
            "commit, `hermetic run` again; otherwise report the failure instead of finishing"
        )
    if record.get("forced"):
        raise HermeticError(
            f"the latest run {ref} was forced: commit, then `hermetic run` without --force"
        )
    if git.changed_since(repo.root, record["commit"], repo.relative(repo.workspace(ws))):
        raise HermeticError(
            f"the notebook changed after the latest run {ref}: `hermetic run` again, "
            "commit the run, then finish"
        )
    git.git(repo.root, "commit", "--quiet", "--allow-empty", "-m", f"hermetic: finish {ws}",
            "-m", f"Run: {ref}")  # fmt: skip
    return Finished(ws, ref, git.head(repo.root))

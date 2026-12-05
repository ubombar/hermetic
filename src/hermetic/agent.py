"""`hermetic agent`: start or resume the workspace's Claude Code session (SPEC 3.3)."""

import os
import shutil
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from hermetic import git
from hermetic.clickhouse import Connection
from hermetic.errors import HermeticError
from hermetic.repo import LINK, Repo, workspace_id


@dataclass(frozen=True)
class Launch:
    cwd: Path
    argv: list[str]
    env: dict[str, str]
    worktree: Path
    resume: bool


TITLE_LENGTH = 60

# Agents run unattended: auto mode, with every tool allowed (researcher's request, 2026-12-05).
PERMISSIONS = [
    "--permission-mode",
    "auto",
    "--allowedTools",
    "Bash",
    "Edit",
    "Write",
    "NotebookEdit",
    "WebFetch",
    "WebSearch",
]


def _check(name: str) -> str:
    name = name.strip()
    if not name or name.startswith("-") or any(c in name for c in "\n\r\0"):
        raise HermeticError(
            f"invalid session name {name!r}: use one line of text that does not start with -"
        )
    return name


def question_title(claude_md: str) -> str | None:
    """Best effort: the text of the first `# Question: <title>` line."""
    prefix = "# Question:"
    line = next((ln for ln in claude_md.splitlines() if ln.startswith(prefix)), None)
    if line is None:
        return None
    title = line[len(prefix) :].strip()
    if len(title) > TITLE_LENGTH:
        title = title[: TITLE_LENGTH - 1].rstrip() + "…"
    return title or None


def session_name(ws: str, name: str | None, claude_md: str) -> str:
    """`Q0001 · <--name or question title>`, else `Q0001 · New Session`."""
    if name is not None:
        name = _check(name)
        return name if name.upper().startswith(ws) else f"{ws} · {name}"
    title = question_title(claude_md)
    return f"{ws} · {title}" if title else f"{ws} · New Session"


def plan(
    cwd: Path, ws: str, resume: bool, env: Mapping[str, str], name: str | None = None
) -> Launch:
    """What `hermetic agent` will exec, without executing it."""
    ws = workspace_id(ws)
    if name is not None and resume:
        raise HermeticError("--name only applies to a new session: a resumed one keeps its name")
    if name is not None:
        _check(name)  # report a bad --name before anything else
    repo = Repo.find(cwd)
    if repo.in_claude_worktree:
        raise HermeticError("inside a .claude/worktrees/ checkout: run `hermetic agent` from main")
    Connection.from_env(env)  # fail now, not when the agent first calls `hermetic nb start`
    worktree = repo.worktree(ws)
    env = {**env, "HERMETIC_QUESTION": ws}
    if resume:
        if not worktree.is_dir():
            raise HermeticError(f"no worktree for {ws}, run without --resume")
        return Launch(worktree, ["claude", *PERMISSIONS, "--continue", "--rc"], env, worktree, True)
    if not git.exists_in_head(repo.root, f".hermetic/workspaces/{ws}"):
        raise HermeticError(
            f"workspace {ws} is not in the current commit: create it with `hermetic new` "
            "or commit it first"
        )
    if worktree.exists():
        raise HermeticError(f"worktree for {ws} already exists, use --resume")
    if git.exists_in_head(repo.root, LINK):
        raise HermeticError(
            f"the repository has its own {LINK}/ at the root, which the agent's {LINK} link "
            "would hide: rename or move it first"
        )
    if git.branch_exists(repo.root, f"worktree-{ws.lower()}"):
        raise HermeticError(
            f"branch worktree-{ws.lower()} already exists without a worktree: "
            f"delete it (git branch -D worktree-{ws.lower()}) or rename it first"
        )
    claude_md = repo.workspace(ws) / "CLAUDE.md"
    text = claude_md.read_text(encoding="utf-8", errors="replace") if claude_md.is_file() else ""
    name = session_name(ws, name, text)
    message = f"Read .hermetic/workspaces/{ws}/CLAUDE.md first, then begin."
    argv = ["claude", *PERMISSIONS, "-w", ws.lower(), "-n", name, "--rc", "--", message]
    return Launch(repo.root, argv, env, worktree, False)


def sparse_patterns(ws: str) -> list[str]:
    """The agent's view: the whole repository except .hermetic/, plus its own two folders."""
    return ["/*", "!/.hermetic/", f"/.hermetic/workspaces/{ws}/", f"/.hermetic/runs/{ws}/"]


def link(worktree: Path, ws: str) -> None:
    """`workspace` -> `.hermetic/workspaces/<ID>`, kept out of git by the shared exclude file."""
    path = worktree / LINK
    if not path.is_symlink() and not path.exists():
        path.symlink_to(Path(".hermetic") / "workspaces" / ws)
    exclude = git.common_dir(worktree) / "info" / "exclude"
    text = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
    if f"/{LINK}" not in text.splitlines():
        exclude.parent.mkdir(parents=True, exist_ok=True)
        prefix = "" if not text or text.endswith("\n") else "\n"
        exclude.write_text(f"{text}{prefix}/{LINK}\n", encoding="utf-8")


def prepare(root: Path, ws: str, worktree: Path) -> None:
    """Create the agent's worktree as `claude -w` would, but sparse, with the link (SPEC 3.3)."""
    branch = f"worktree-{ws.lower()}"
    git.git(root, "worktree", "add", "--quiet", "--no-checkout", "-b", branch, str(worktree))
    try:
        git.git(worktree, "sparse-checkout", "set", "--no-cone", *sparse_patterns(ws))
        git.git(worktree, "checkout", "--quiet")
        link(worktree, ws)
    except (HermeticError, OSError):
        git.git(root, "worktree", "remove", "--force", str(worktree))
        git.git(root, "branch", "-D", branch)
        raise


def agent(cwd: Path, ws: str, resume: bool, name: str | None = None) -> None:
    launch = plan(cwd, ws, resume, os.environ, name)
    if shutil.which(launch.argv[0], path=launch.env.get("PATH")) is None:
        raise HermeticError("`claude` was not found on PATH: install Claude Code")
    ws = workspace_id(ws)
    if launch.resume:
        link(launch.worktree, ws)
    else:
        prepare(launch.cwd, ws, launch.worktree)
    os.chdir(launch.cwd)
    try:
        os.execvpe(launch.argv[0], launch.argv, launch.env)
    except FileNotFoundError as exc:
        raise HermeticError("`claude` was not found on PATH: install Claude Code") from exc

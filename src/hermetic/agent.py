"""`hermetic agent`: start or resume the workspace's Claude Code session (SPEC 3.3)."""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from hermetic import git
from hermetic.clickhouse import Connection
from hermetic.errors import HermeticError
from hermetic.repo import Repo, workspace_id


@dataclass(frozen=True)
class Launch:
    cwd: Path
    argv: list[str]
    env: dict[str, str]


TITLE_LENGTH = 60


def _check(name: str) -> str:
    name = name.strip()
    if not name or name.startswith("-") or any(c in name for c in "\n\r\0"):
        raise HermeticError(
            f"invalid session name {name!r}: use one line of text that does not start with -"
        )
    return name


def question_title(claude_md: str) -> str | None:
    """Best effort: the question's `#` heading, i.e. the first line under `## Question`."""
    lines = claude_md.splitlines()
    try:
        start = next(i for i, line in enumerate(lines) if line.strip() == "## Question")
    except StopIteration:
        return None
    first = next((line.strip() for line in lines[start + 1 :] if line.strip()), "")
    if not first.startswith("#"):
        return None
    title = first.lstrip("#").strip()
    if len(title) > TITLE_LENGTH:
        title = title[: TITLE_LENGTH - 1].rstrip() + "…"
    return title or None


def session_name(ws: str, name: str | None, claude_md: str) -> str:
    """Always starts with the ID: `Q0001 · <--name or question title>`, else `Q0001 New Session`."""
    if name is not None:
        name = _check(name)
        return name if name.upper().startswith(ws) else f"{ws} · {name}"
    title = question_title(claude_md)
    return f"{ws} · {title}" if title else f"{ws} New Session"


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
    Connection.from_env(env)  # fail now, not when the agent first calls `hermetic explore`
    worktree = repo.worktree(ws)
    env = {**env, "HERMETIC_QUESTION": ws}
    if resume:
        if not worktree.is_dir():
            raise HermeticError(f"no worktree for {ws}, run without --resume")
        return Launch(worktree, ["claude", "--continue", "--rc"], env)
    if not git.exists_in_head(repo.root, f".hermetic/workspaces/{ws}"):
        raise HermeticError(
            f"workspace {ws} is not in the current commit: create it with `hermetic new` "
            "or commit it first"
        )
    if worktree.exists():
        raise HermeticError(f"worktree for {ws} already exists, use --resume")
    claude_md = repo.workspace(ws) / "CLAUDE.md"
    text = claude_md.read_text(encoding="utf-8", errors="replace") if claude_md.is_file() else ""
    name = session_name(ws, name, text)
    message = f"Read .hermetic/workspaces/{ws}/CLAUDE.md first, then begin."
    return Launch(repo.root, ["claude", "-w", ws.lower(), "-n", name, "--rc", "--", message], env)


def agent(cwd: Path, ws: str, resume: bool, name: str | None = None) -> None:
    launch = plan(cwd, ws, resume, os.environ, name)
    os.chdir(launch.cwd)
    try:
        os.execvpe(launch.argv[0], launch.argv, launch.env)
    except FileNotFoundError as exc:
        raise HermeticError("`claude` was not found on PATH: install Claude Code") from exc

"""The git CLI, through subprocess."""

import subprocess
from pathlib import Path

from hermetic.errors import HermeticError


def git(cwd: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if result.returncode != 0:
        detail = result.stderr.strip().splitlines()
        raise HermeticError(f"git {args[0]} failed: {detail[-1] if detail else 'no output'}")
    return result.stdout


def is_repo(cwd: Path) -> bool:
    result = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"], cwd=cwd, capture_output=True, text=True
    )
    return result.returncode == 0


def toplevel(cwd: Path) -> Path:
    result = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"], cwd=cwd, capture_output=True, text=True
    )
    if result.returncode != 0:
        raise HermeticError("not inside a git repository: run hermetic in your research repo")
    return Path(result.stdout.strip())


def dirty_paths(cwd: Path) -> list[str]:
    """Paths that `git status --porcelain` reports (new path for renames)."""
    out = git(cwd, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    entries = out.split("\0")
    paths: list[str] = []
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if not entry:
            continue
        status, path = entry[:2], entry[3:]
        paths.append(path)
        if "R" in status or "C" in status:
            i += 1  # the next entry is the original path
    return paths


def head(cwd: Path) -> str:
    return git(cwd, "rev-parse", "HEAD").strip()


def last_commit(cwd: Path, path: str) -> str:
    return git(cwd, "log", "-1", "--format=%H", "--", path).strip()


def exists_in_head(cwd: Path, path: str) -> bool:
    result = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", f"HEAD:{path}"],
        cwd=cwd,
        capture_output=True,
        text=True,
    )
    return result.returncode == 0


def branch_exists(cwd: Path, branch: str) -> bool:
    result = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"],
        cwd=cwd,
        capture_output=True,
        text=True,
    )
    return result.returncode == 0


def changed_since(cwd: Path, commit: str, path: str) -> bool:
    """Whether `path` differs between `commit` and HEAD."""
    result = subprocess.run(
        ["git", "diff", "--quiet", commit, "HEAD", "--", path], cwd=cwd, capture_output=True
    )
    if result.returncode > 1:
        raise HermeticError(f"git diff failed: is {commit[:12]} a commit of this repository?")
    return result.returncode == 1


def commit_paths(cwd: Path, path: str, message: str) -> None:
    git(cwd, "add", "--", path)
    git(cwd, "commit", "--quiet", "-m", message, "--", path)


def common_dir(cwd: Path) -> Path:
    """The shared .git directory: the same for the main checkout and all its worktrees."""
    return Path(git(cwd, "rev-parse", "--path-format=absolute", "--git-common-dir").strip())

"""All host git calls (DESIGN 6). Phase 1 only needs the mirror to be created."""

import os
import subprocess
from pathlib import Path

from hermetic.errors import HermeticError

_SAFE_ENV = {
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_ATTR_NOSYSTEM": "1",
}
_SAFE_CONFIG = (
    "-c", "core.hooksPath=/dev/null",
    "-c", "core.fsmonitor=false",
    "-c", "protocol.file.allow=always",
    "-c", "transfer.fsckObjects=true",
)  # fmt: skip


def _subcommand(args: list[str]) -> str:
    """The git subcommand in `args`, skipping global options such as `-c x=y`."""
    skip_next = False
    for arg in args:
        if skip_next:
            skip_next = False
        elif arg in ("-c", "--git-dir", "-C", "--work-tree"):
            skip_next = True
        elif not arg.startswith("-"):
            return arg
    return "command"


def _git(args: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    """Run git with the safe environment and configuration of DESIGN 6.1."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(_SAFE_ENV)
    try:
        result = subprocess.run(
            ["git", *_SAFE_CONFIG, *args],
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError as e:
        raise HermeticError("git is not installed", hint="install git and try again") from e
    if result.returncode != 0:
        raise HermeticError(f"git {_subcommand(args)} failed: {result.stderr.strip()}")
    return result


def init_mirror(path: Path) -> None:
    """Create the empty bare host mirror at `path` (FR-INIT-2)."""
    _git(["-c", "init.defaultBranch=main", "init", "--bare", "--quiet", str(path)])

"""Task name rule and validation of relative paths (SR-1)."""

import re

from hermetic.errors import HermeticError

TASK_NAME_RE = re.compile(r"[a-z][a-z0-9_]{0,47}")
NAME_RULE = (
    "task names are snake_case: lowercase letters, digits and '_', "
    "starting with a letter, at most 48 characters"
)


def is_task_name(name: str) -> bool:
    return TASK_NAME_RE.fullmatch(name) is not None


def validate_task_name(name: str) -> str:
    """Return `name` if it follows the naming rule, otherwise raise."""
    if not is_task_name(name):
        raise HermeticError(f"invalid task name {name!r}", hint=NAME_RULE)
    return name


def split_rel_path(path: str, what: str = "path") -> list[str]:
    """Validate a relative POSIX path and return its parts.

    One trailing '/' is allowed (it denotes a directory). Refuses empty paths, absolute
    paths, '..', '.', empty parts and control characters.
    """
    hint = f"use a relative path such as 'results/table.csv'; {what}s may not contain '..'"
    if not isinstance(path, str) or not path:
        raise HermeticError(f"invalid {what}: empty path", hint=hint)
    if any(ord(c) < 32 or ord(c) == 127 for c in path):
        raise HermeticError(f"invalid {what} {path!r}: contains control characters", hint=hint)
    if path.startswith("/"):
        raise HermeticError(f"invalid {what} {path!r}: absolute paths are not allowed", hint=hint)
    body = path[:-1] if path.endswith("/") else path
    parts = body.split("/")
    for part in parts:
        if part == "":
            raise HermeticError(f"invalid {what} {path!r}: empty path component", hint=hint)
        if part in (".", ".."):
            raise HermeticError(f"invalid {what} {path!r}: '{part}' is not allowed", hint=hint)
    return parts

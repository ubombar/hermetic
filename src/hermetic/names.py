"""Validation of task names, versions, file names and relative paths (README 4.1, SR-3)."""

import re

from hermetic.errors import HermeticError

TASK_NAME_MAX = 48
_TASK_RE = re.compile(r"[a-z][a-z0-9_]*")
_VERSION_RE = re.compile(r"v([1-9][0-9]*)")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
# ':' and ',' break Docker volume arguments and comma-separated one-line reasons.
_FORBIDDEN_PATH_CHARS = ":,"


def is_task_name(name: str) -> bool:
    """Return whether `name` follows the task naming rule."""
    return (
        isinstance(name, str)
        and len(name) <= TASK_NAME_MAX
        and _TASK_RE.fullmatch(name) is not None
    )


def validate_task(name: str) -> str:
    """Return `name` if it is a valid task name, else raise."""
    if not is_task_name(name):
        raise HermeticError(
            f"invalid task name {name!r}",
            hint="task names are snake_case: lowercase letters, digits and '_', "
            f"starting with a letter, at most {TASK_NAME_MAX} characters",
        )
    return name


def is_version(version: str) -> bool:
    """Return whether `version` is `v<N>` with N a positive integer without leading zeros."""
    return isinstance(version, str) and _VERSION_RE.fullmatch(version) is not None


def validate_version(version: str) -> str:
    """Return `version` if it is valid, else raise."""
    if not is_version(version):
        raise HermeticError(
            f"invalid version {version!r}",
            hint="versions are 'v' followed by a positive integer without leading zeros, e.g. v3",
        )
    return version


def parse_version(version: str) -> int:
    """Return N for `v<N>`."""
    return int(validate_version(version)[1:])


def format_version(number: int) -> str:
    """Return `v<N>` for a positive integer N."""
    if isinstance(number, bool) or not isinstance(number, int) or number < 1:
        raise HermeticError(f"invalid version number {number!r}")
    return f"v{number}"


def validate_filename(name: str) -> str:
    """Return `name` if it is a single, ordinary path component, else raise."""
    if (
        not isinstance(name, str)
        or name in ("", ".", "..")
        or "/" in name
        or _CONTROL_RE.search(name)
    ):
        raise HermeticError(f"invalid file name {name!r}")
    return name


def relpath_problem(path: object, *, allow_trailing_slash: bool = False) -> str | None:
    """Return why `path` is not a safe relative POSIX path, or None if it is."""
    if not isinstance(path, str):
        return "must be a string"
    if path == "":
        return "must not be empty"
    if _CONTROL_RE.search(path):
        return "must not contain control characters"
    if any(c in path for c in _FORBIDDEN_PATH_CHARS):
        return "must not contain ':' or ','"
    if path.startswith("/"):
        return "must be relative (no leading '/')"
    body = path[:-1] if allow_trailing_slash and path.endswith("/") else path
    parts = body.split("/")
    if ".." in parts:
        return "must not contain '..'"
    if "" in parts:
        return "must not contain empty components ('//' or a trailing '/')"
    if "." in parts:
        return "must not contain '.' components"
    return None


def validate_relpath(path: str, *, allow_trailing_slash: bool = False, what: str = "path") -> str:
    """Return `path` if it is a safe relative path, else raise."""
    problem = relpath_problem(path, allow_trailing_slash=allow_trailing_slash)
    if problem is not None:
        raise HermeticError(f"invalid {what} {path!r}: {problem}")
    return path

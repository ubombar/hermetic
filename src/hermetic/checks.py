"""The submission checks of README 6.2, on an exported tree plus the history root."""

import contextlib
import re
import stat
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

from hermetic.errors import HermeticError
from hermetic.fsutil import read_bytes_nofollow
from hermetic.manifest import MANIFEST_NAME, Manifest, parse_text

REQUIRED_FILES = ("main.py", MANIFEST_NAME, "pyproject.toml", "uv.lock", ".python-version")
_ROOT_SOURCES = ({"virtual": "."}, {"editable": "."})
_GIT_SCHEMES = ("https", "ssh", "git+ssh")
_COMMIT_RE = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


def _regular(path: Path) -> bool:
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except FileNotFoundError:
        return False


def input_problem(history: Path, relpath: str) -> str | None:
    """Why a declared input is not usable under `history`, or None.

    Every component is checked with lstat: symlinks anywhere on the path are refused, so
    nothing outside the history can be reached.
    """
    current = Path(history)
    parts = relpath.split("/")
    for i, part in enumerate(parts):
        current = current / part
        try:
            mode = current.lstat().st_mode
        except FileNotFoundError:
            return f"input {relpath} does not exist under the history"
        except OSError as e:
            return f"input {relpath} cannot be read ({e.strerror})"
        if stat.S_ISLNK(mode):
            return f"input {relpath}: {'/'.join(parts[: i + 1])} is a symlink"
        last = i == len(parts) - 1
        if not last and not stat.S_ISDIR(mode):
            return f"input {relpath}: {'/'.join(parts[: i + 1])} is not a directory"
        if last and not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
            return f"input {relpath} is not a regular file or directory"
    return None


def normalize_name(name: str) -> str:
    """PEP 503 normalisation of a package name."""
    return re.sub(r"[-_.]+", "-", name).lower()


def project_name(pyproject_text: str) -> str | None:
    """`[project].name` from pyproject.toml, or None if absent or unreadable."""
    try:
        name = tomllib.loads(pyproject_text).get("project", {}).get("name")
    except (tomllib.TOMLDecodeError, AttributeError):
        return None
    return name if isinstance(name, str) and name else None


def _registry_ok(value: object) -> bool:
    if not isinstance(value, str):
        return False
    parts = urlsplit(value)
    return parts.scheme in ("https", "http") and bool(parts.netloc)


def _git_ok(value: object) -> bool:
    if not isinstance(value, str):
        return False
    parts = urlsplit(value)
    return (
        parts.scheme in _GIT_SCHEMES
        and bool(parts.netloc)
        and _COMMIT_RE.fullmatch(parts.fragment) is not None
    )


def lock_problems(text: str, root_name: str | None) -> list[str]:
    """Problems with `uv.lock`: only registry and pinned git sources, plus the root project.

    Registry sources must be http(s) URLs; git sources must use https, ssh or git+ssh and be
    pinned to a full commit (`#<sha>`). Only the package named `root_name` (the project in
    pyproject.toml) may have the source `virtual = "."` or `editable = "."`.
    """
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        return [f"uv.lock is not valid TOML: {e}"]
    packages = data.get("package", [])
    if not isinstance(packages, list):
        return ["uv.lock: 'package' must be an array of tables"]
    root = normalize_name(root_name) if root_name else None
    problems = []
    for package in packages:
        if not isinstance(package, dict):
            problems.append("uv.lock: malformed package entry")
            continue
        name = package.get("name")
        source = package.get("source")
        if not isinstance(name, str) or not isinstance(source, dict) or len(source) != 1:
            problems.append(f"uv.lock: package {name!r} has a missing or malformed source")
            continue
        kind, value = next(iter(source.items()))
        if source in _ROOT_SOURCES and root is not None and normalize_name(name) == root:
            continue  # the project itself
        if (kind == "registry" and _registry_ok(value)) or (kind == "git" and _git_ok(value)):
            continue
        problems.append(
            f"uv.lock: package {name} has the source {kind} = {value!r}; only registry "
            "(http/https) and git sources pinned to a commit (https, ssh, git+ssh) are allowed"
        )
    return problems


def run(code_dir: Path, history: Path) -> tuple[Manifest | None, list[str]]:
    """Check the files of a commit in `code_dir`; return the manifest and the problems."""
    code_dir = Path(code_dir)
    problems = [
        f"{name} is missing at the workspace root (or is not a regular file)"
        for name in REQUIRED_FILES
        if not _regular(code_dir / name)
    ]
    manifest = None
    if _regular(code_dir / MANIFEST_NAME):
        try:
            text = read_bytes_nofollow(code_dir / MANIFEST_NAME).decode("utf-8")
        except (HermeticError, UnicodeDecodeError):
            problems.append("manifest.yml cannot be read as UTF-8 text")
        else:
            manifest, manifest_problems = parse_text(text)
            problems += [f"manifest.yml: {p}" for p in manifest_problems]
    if manifest is not None:
        problems += [p for i in manifest.inputs if (p := input_problem(history, i))]
    root_name = None
    if _regular(code_dir / "pyproject.toml"):
        with contextlib.suppress(HermeticError, UnicodeDecodeError):
            root_name = project_name(read_bytes_nofollow(code_dir / "pyproject.toml").decode())
        if root_name is None:
            problems.append("pyproject.toml has no readable [project] name")
    if _regular(code_dir / "uv.lock"):
        try:
            lock_text = read_bytes_nofollow(code_dir / "uv.lock").decode("utf-8")
        except (HermeticError, UnicodeDecodeError):
            problems.append("uv.lock cannot be read as UTF-8 text")
        else:
            problems += lock_problems(lock_text, root_name)
    return (manifest if not problems else None), problems

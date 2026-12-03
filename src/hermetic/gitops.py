"""All git calls (DESIGN 6): the host mirror, bundles, and tree export.

Host code only ever passes the mirror (`--git-dir=<mirror>`) as the repository (SR-5).
`hermetic-agent` uses the same helpers on its own workspace inside the container.
"""

import contextlib
import os
import re
import subprocess
import threading
from collections.abc import Generator
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from hermetic.errors import HermeticError
from hermetic.fsutil import open_regular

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


def _env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(_SAFE_ENV)
    return env


def _git(args: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    """Run git with the safe environment and configuration of DESIGN 6.1."""
    try:
        result = subprocess.run(
            ["git", *_SAFE_CONFIG, *args],
            cwd=cwd,
            env=_env(),
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError as e:
        raise HermeticError("git is not installed", hint="install git and try again") from e
    if result.returncode != 0:
        raise HermeticError(f"git {_subcommand(args)} failed: {result.stderr.strip()}")
    return result


def git(args: list[str]) -> subprocess.CompletedProcess[str]:
    """Run a git command (with repository arguments in `args`) in the safe environment."""
    return _git(args)


def mirror_args(mirror: Path) -> list[str]:
    """Repository arguments for the host mirror."""
    return [f"--git-dir={mirror}"]


def workspace_args(workspace: Path) -> list[str]:
    """Repository arguments for the agent's own workspace (agent side only)."""
    return ["-C", str(workspace)]


def init_mirror(path: Path) -> None:
    """Create the empty bare host mirror at `path` (FR-INIT-2)."""
    _git(["-c", "init.defaultBranch=main", "init", "--bare", "--quiet", str(path)])


# Bundles (DESIGN 6.2) ---------------------------------------------------------------------

BUNDLE_HEADER_MAX = 1024 * 1024
MAX_TREE_ENTRIES = 200_000
MAX_EXPORT_BYTES = 10 * 1024**3
MAX_SYMLINK_TARGET = 4096


class HostGitError(HermeticError):
    """A git failure caused by the host (mirror, disk), not by the submitted bundle."""


# Substrings of git error output that point at the host rather than at the bundle.
_HOST_FAILURE_MARKERS = (
    "cannot lock ref",
    "unable to create",
    ".lock': file exists",
    "no space left",
    "disk quota",
    "read-only file system",
    "permission denied",
    "not a git repository",
    "unable to write",
    "insufficient permission",
)
_SHA1_RE = re.compile(rb"[0-9a-f]{40}")
_SHA256_RE = re.compile(rb"[0-9a-f]{64}")
_REFNAME_RE = re.compile(rb"[\x21-\x7e]+")


@dataclass(frozen=True)
class BundleHeader:
    """The parsed header of a git bundle."""

    version: int
    prerequisites: tuple[str, ...]
    heads: tuple[tuple[str, str], ...]  # (object id, ref name)


def parse_bundle_header(data: bytes) -> BundleHeader:
    """Parse the start of a bundle file without git; raise on any deviation."""
    if data.startswith(b"# v2 git bundle\n"):
        version = 2
    elif data.startswith(b"# v3 git bundle\n"):
        version = 3
    else:
        raise HermeticError("not a git bundle (bad signature)")
    end = data.find(b"\n\n")
    if end < 0:
        raise HermeticError("malformed bundle: header not terminated")
    lines = data[: end + 1].split(b"\n")[1:-1]
    sha_re = _SHA1_RE
    prerequisites: list[str] = []
    heads: list[tuple[str, str]] = []
    in_capabilities = version == 3
    for line in lines:
        if in_capabilities and line.startswith(b"@"):
            key, _, value = line[1:].partition(b"=")
            if key == b"object-format" and value == b"sha256":
                sha_re = _SHA256_RE
            elif key != b"object-format" or value != b"sha1":
                raise HermeticError(f"unsupported bundle capability {line[:80]!r}")
            continue
        in_capabilities = False
        if line.startswith(b"-"):
            sha = line[1:].split(b" ", 1)[0]
            if not sha_re.fullmatch(sha):
                raise HermeticError("malformed bundle: bad prerequisite line")
            prerequisites.append(sha.decode())
            continue
        sha, sep, ref = line.partition(b" ")
        if not sep or not sha_re.fullmatch(sha) or not _REFNAME_RE.fullmatch(ref):
            raise HermeticError("malformed bundle: bad reference line")
        heads.append((sha.decode(), ref.decode()))
    return BundleHeader(version, tuple(prerequisites), tuple(heads))


def read_bundle_header(path: Path) -> BundleHeader:
    """Read and parse the header of the bundle at `path` (a regular file, not followed)."""
    with open_regular(path, "read bundle") as f:
        data = f.read(BUNDLE_HEADER_MAX)
    return parse_bundle_header(data)


def single_head(header: BundleHeader) -> str:
    """Return the only head of a self-contained bundle, or raise (FR-ING-3)."""
    if header.prerequisites:
        raise HermeticError(
            f"bundle has {len(header.prerequisites)} prerequisite(s); it must contain the full "
            "history of HEAD"
        )
    if len(header.heads) != 1:
        raise HermeticError(f"bundle has {len(header.heads)} heads; exactly one is required")
    return header.heads[0][0]


def object_type(repo: list[str], obj: str) -> str:
    """The type of object `obj` (commit, tree, blob, tag)."""
    return _git([*repo, "cat-file", "-t", obj]).stdout.strip()


def check_mirror(mirror: Path) -> None:
    """Raise `HostGitError` unless the mirror is a usable bare repository."""
    try:
        out = _git([*mirror_args(mirror), "rev-parse", "--is-bare-repository"]).stdout
    except HermeticError as e:
        raise HostGitError(f"the host mirror {mirror} is broken: {e.message}") from e
    if out.strip() != "true":
        raise HostGitError(f"the host mirror {mirror} is not a bare repository")


def fetch_bundle(mirror: Path, bundle: Path, head: str, ref: str) -> None:
    """Fetch commit `head` from `bundle` into the mirror as `ref`, with object checking.

    Raises `HermeticError` if the bundle is bad or the fetched object is not a commit
    (FR-ING-4), and `HostGitError` if the failure looks like a host problem (broken mirror,
    stale lock, full disk), judged by checking the mirror first and by git's error text.
    """
    check_mirror(mirror)
    try:
        _git([
            *mirror_args(mirror), "fetch", "--quiet", "--no-tags", "--no-write-fetch-head",
            str(Path(bundle).absolute()), f"+{head}:{ref}",
        ])  # fmt: skip
    except HermeticError as e:
        if any(marker in e.message.lower() for marker in _HOST_FAILURE_MARKERS):
            raise HostGitError(e.message) from e
        raise
    if object_type(mirror_args(mirror), head) != "commit":
        delete_ref(mirror, ref)
        raise HermeticError(f"bundle head {head} is not a commit")
    resolved = _git([*mirror_args(mirror), "rev-parse", "--verify", f"{ref}^{{commit}}"])
    if resolved.stdout.strip() != head:
        raise HermeticError(f"{ref} does not point at {head} after fetching")


def delete_ref(mirror: Path, ref: str) -> None:
    """Delete `ref` from the mirror if it exists."""
    _git([*mirror_args(mirror), "update-ref", "-d", ref])


def read_blob(repo: list[str], commit: str, path: str, limit: int) -> bytes | None:
    """The content of `path` in `commit`, or None if it is absent, not a blob, or too large."""
    spec = f"{commit}:{path}"
    try:
        if object_type(repo, spec) != "blob":
            return None
        if int(_git([*repo, "cat-file", "-s", spec]).stdout) > limit:
            return None
    except HermeticError:
        return None
    result = subprocess.run(
        ["git", *_SAFE_CONFIG, *repo, "cat-file", "blob", spec],
        env=_env(), capture_output=True, check=False,
    )  # fmt: skip
    return result.stdout if result.returncode == 0 else None


# Trees (DESIGN 6.3) -------------------------------------------------------------------------


def tree_listing(repo: list[str], commit: str) -> list[str]:
    """`git ls-tree -r -l --full-tree` of `commit`, one entry per line (for provenance)."""
    out = _git([*repo, "ls-tree", "-r", "-l", "--full-tree", commit]).stdout
    return out.splitlines()


@dataclass(frozen=True)
class TreeEntry:
    mode: str
    kind: str
    obj: str
    path: str
    size: int


def _tree_entries(repo: list[str], commit: str) -> list[TreeEntry]:
    result = subprocess.run(
        ["git", *_SAFE_CONFIG, *repo, "ls-tree", "-r", "-z", "-l", "--full-tree", commit],
        env=_env(), capture_output=True, check=False,
    )  # fmt: skip
    if result.returncode != 0:
        raise HermeticError(f"git ls-tree failed: {result.stderr.decode(errors='replace')}")
    records = [r for r in result.stdout.split(b"\0") if r]
    if len(records) > MAX_TREE_ENTRIES:
        raise HermeticError(f"the commit has more than {MAX_TREE_ENTRIES} files")
    entries = []
    for record in records:
        meta, _, raw_path = record.partition(b"\t")
        mode, kind, obj, size_text = meta.decode().split()
        size = int(size_text) if size_text.isdigit() else 0
        try:
            path = raw_path.decode("utf-8")
        except UnicodeDecodeError as e:
            raise HermeticError(f"tree path {raw_path!r} is not valid UTF-8") from e
        problem = tree_path_problem(path)
        if problem:
            raise HermeticError(f"unsafe tree path {path!r}: {problem}")
        entries.append(TreeEntry(mode, kind, obj, path, size))
    return entries


def tree_path_problem(path: str) -> str | None:
    """Why a path from a git tree cannot be written safely, or None."""
    if not path or path.startswith("/") or "\0" in path:
        return "empty, absolute or containing NUL"
    parts = path.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return "contains an empty, '.' or '..' component"
    if any(p.lower() == ".git" for p in parts):
        return "contains a .git component"
    return None


_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


def _open_parent(root_fd: int, path: str) -> tuple[int, str]:
    """Open (creating as needed) the parent directory of `path`, never following symlinks."""
    *dirs, name = path.split("/")
    fd = os.dup(root_fd)
    try:
        for part in dirs:
            with contextlib.suppress(FileExistsError):
                os.mkdir(part, 0o755, dir_fd=fd)
            try:
                child = os.open(part, _DIR_FLAGS, dir_fd=fd)
            except OSError as e:
                raise HermeticError(f"cannot export {path}: {part} is not a directory") from e
            os.close(fd)
            fd = child
    except BaseException:
        os.close(fd)
        raise
    return fd, name


def _blobs(repo: list[str], objs: list[str]) -> Generator[tuple[str, int, IO[bytes]]]:
    """Stream blobs through one `git cat-file --batch`; yield (oid, size, stream)."""
    proc = subprocess.Popen(
        ["git", *_SAFE_CONFIG, *repo, "cat-file", "--batch"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=_env(),
    )  # fmt: skip
    assert proc.stdin is not None and proc.stdout is not None  # noqa: S101 (Popen with PIPE)
    stdin, stdout = proc.stdin, proc.stdout

    def feed() -> None:
        try:
            for obj in objs:
                stdin.write(obj.encode() + b"\n")
            stdin.close()
        except BrokenPipeError:
            pass

    feeder = threading.Thread(target=feed, daemon=True)
    feeder.start()
    try:
        for obj in objs:
            header = stdout.readline().split()
            if len(header) != 3 or header[1] != b"blob" or header[0].decode() != obj:
                raise HermeticError(f"cannot read blob {obj} from git")
            yield obj, int(header[2]), stdout
            if stdout.read(1) != b"\n":
                raise HermeticError("unexpected output from git cat-file")
    finally:
        proc.kill()
        proc.wait()
        feeder.join()


def _write_stream(fd: int, src: IO[bytes], size: int, mode: int) -> None:
    os.fchmod(fd, mode)  # exact mode regardless of umask
    with os.fdopen(fd, "wb") as out:
        remaining = size
        while remaining:
            chunk = src.read(min(remaining, 1024 * 1024))
            if not chunk:
                raise HermeticError("unexpected end of git output")
            out.write(chunk)
            remaining -= len(chunk)


def export_tree(repo: list[str], commit: str, dest: Path) -> None:
    """Write the tree of `commit` into the new directory `dest` (DESIGN 6.3).

    Regular files get mode 0644 or 0755, symlinks are recreated as symlinks (never
    followed), submodules are refused. Paths are validated, and every directory is opened
    without following symlinks, so no entry can be written outside `dest`. On failure the
    partly written `dest` is left for the caller to delete.
    """
    entries = _tree_entries(repo, commit)
    for e in entries:
        if e.mode == "160000":
            raise HermeticError(f"submodules are not supported: {e.path}")
        if e.mode not in ("100644", "100755", "120000") or e.kind != "blob":
            raise HermeticError(f"unsupported tree entry {e.mode} {e.kind} {e.path}")
        if e.mode == "120000" and e.size > MAX_SYMLINK_TARGET:
            raise HermeticError(f"cannot export {e.path}: symlink target longer than 4096 bytes")
    total = sum(e.size for e in entries)
    if total > MAX_EXPORT_BYTES:
        raise HermeticError(
            f"the commit's files total {total} bytes, more than the limit of {MAX_EXPORT_BYTES}"
        )
    Path(dest).mkdir()
    root_fd = os.open(dest, _DIR_FLAGS)
    blobs = _blobs(repo, [e.obj for e in entries])
    try:
        for entry, (_, size, stream) in zip(entries, blobs, strict=True):
            try:
                parent, name = _open_parent(root_fd, entry.path)
            except OSError as e:
                raise HermeticError(f"cannot export {entry.path}: {e.strerror}") from e
            try:
                if entry.mode == "120000":
                    os.symlink(stream.read(size), name, dir_fd=parent)
                else:
                    mode = 0o755 if entry.mode == "100755" else 0o644
                    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
                    _write_stream(os.open(name, flags, mode, dir_fd=parent), stream, size, mode)
            except FileExistsError as e:
                raise HermeticError(f"cannot export {entry.path}: already exists") from e
            except (OSError, ValueError) as e:
                raise HermeticError(f"cannot export {entry.path}: {e}") from e
            finally:
                os.close(parent)
    finally:
        blobs.close()
        os.close(root_fd)

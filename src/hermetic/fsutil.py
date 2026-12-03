"""File system helpers that never follow symlinks in agent-produced trees (SR-4)."""

import contextlib
import hashlib
import os
import shutil
import stat
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO, cast

import yaml

from hermetic.errors import HermeticError

_CHUNK = 1024 * 1024
# O_NONBLOCK keeps opening a FIFO from blocking; it has no effect on regular files.
_NOFOLLOW_READ = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC


def fsync_dir(path: Path) -> None:
    """Flush a directory entry change (best effort)."""
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def atomic_write_bytes(path: Path, data: bytes, mode: int = 0o644) -> None:
    """Write `data` to `path` atomically: temporary file in the same directory, fsync, rename."""
    path = Path(path)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        Path(tmp).chmod(mode)
        Path(tmp).replace(path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            Path(tmp).unlink()
        raise
    fsync_dir(path.parent)


def atomic_write_text(path: Path, text: str, mode: int = 0o644) -> None:
    """Write UTF-8 `text` to `path` atomically."""
    atomic_write_bytes(path, text.encode("utf-8"), mode)


def dump_yaml(data: Any) -> str:
    """Serialise `data` as block-style YAML, keeping key order (DESIGN 10)."""
    return yaml.safe_dump(data, sort_keys=False, default_flow_style=False, allow_unicode=True)


def write_yaml(path: Path, data: Any) -> None:
    """Write `data` as YAML to `path` atomically."""
    atomic_write_text(path, dump_yaml(data))


def open_regular(path: Path | str, action: str = "read", dir_fd: int | None = None) -> BinaryIO:
    """Open a regular file for reading without following a symlink at its last component."""
    try:
        fd = os.open(path, _NOFOLLOW_READ, dir_fd=dir_fd)
    except OSError as e:
        raise HermeticError(f"cannot {action} {path}: not a regular file ({e.strerror})") from e
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise HermeticError(f"cannot {action} {path}: not a regular file")
    return os.fdopen(fd, "rb")


def read_bytes_nofollow(path: Path) -> bytes:
    """Read a regular file without following a symlink at its last component."""
    with open_regular(path) as f:
        return f.read()


def read_text_nofollow(path: Path) -> str:
    """Read a UTF-8 regular file without following a symlink at its last component."""
    try:
        return read_bytes_nofollow(path).decode("utf-8")
    except UnicodeDecodeError as e:
        raise HermeticError(f"cannot read {path}: not valid UTF-8") from e


def read_yaml(path: Path) -> Any:
    """Load a YAML file with `yaml.safe_load`, without following symlinks."""
    text = read_text_nofollow(path)
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError as e:
        # Only the position is reported: the error text can quote file content (secrets).
        mark = getattr(e, "problem_mark", None)
        where = f" (line {mark.line + 1}, column {mark.column + 1})" if mark else ""
        raise HermeticError(f"{path} is not valid YAML{where}") from None


def sha256_file(path: Path) -> tuple[str, int]:
    """Return the SHA-256 hex digest and size of a regular file, never following symlinks."""
    digest = hashlib.sha256()
    size = 0
    with open_regular(path, "hash") as f:
        while chunk := f.read(_CHUNK):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_CHMOD_NOFOLLOW = os.chmod in os.supports_follow_symlinks


def chmod_at(dir_fd: int, name: str, mode: int) -> None:
    """chmod `name` relative to `dir_fd`, not following a symlink where the OS allows it.

    Only call it on entries already known (by lstat) to be regular files or directories.
    """
    os.chmod(name, mode, dir_fd=dir_fd, follow_symlinks=not _CHMOD_NOFOLLOW)


def _identity(st: os.stat_result) -> tuple[int, int]:
    return st.st_dev, st.st_ino


def _list(fd: int) -> list[tuple[str, os.stat_result]]:
    with os.scandir(fd) as it:
        entries = [(e.name, e.stat(follow_symlinks=False)) for e in it]
    return sorted(entries)


@dataclass
class Event:
    """One step of a `Walker`.

    `kind` is "enter" for every entry (before its children), "leave" for a directory whose
    children have all been visited, and "unreadable" for a directory that could not be
    opened (it is not descended into). `dir_fd` is the open directory containing `name`;
    it is valid only until the walker resumes.
    """

    kind: str
    rel: str
    name: str
    st: os.stat_result
    dir_fd: int

    @property
    def is_dir(self) -> bool:
        return stat.S_ISDIR(self.st.st_mode)


@dataclass
class _Frame:
    fd: int | None
    ident: tuple[int, int]
    entries: list[tuple[str, os.stat_result]]
    rel: str
    name: str = ""
    st: os.stat_result | None = None
    index: int = 0


class Walker:
    """Depth-first, sorted, symlink-safe traversal using directory file descriptors.

    Paths are never resolved as a whole, so neither path length nor depth matters, and at
    most two directory descriptors are open at a time (ancestors are reopened through `..`
    and checked by device and inode). Call `skip()` after an "enter" event of a directory
    to not descend into it.
    """

    def __init__(self, root: Path | str, dir_fd: int | None = None) -> None:
        self._root = root
        self._dir_fd = dir_fd
        self._skip = False

    def skip(self) -> None:
        """Do not descend into the directory of the last "enter" event."""
        self._skip = True

    def __iter__(self) -> Iterator[Event]:
        try:
            fd = os.open(self._root, _DIR_FLAGS, dir_fd=self._dir_fd)
        except OSError as e:
            raise HermeticError(f"{self._root} is not a directory or unreadable") from e
        stack = [_Frame(fd, _identity(os.fstat(fd)), [], "")]
        try:
            stack[0].entries = _list(fd)
            while stack:
                yield from self._step(stack)
        finally:
            for frame in stack:
                if frame.fd is not None:
                    os.close(frame.fd)

    def _step(self, stack: list[_Frame]) -> Iterator[Event]:
        top = stack[-1]
        top_fd = cast(int, top.fd)  # only the top frame's directory is open
        if top.index < len(top.entries):
            name, st = top.entries[top.index]
            top.index += 1
            rel = top.rel + name
            self._skip = False
            yield Event("enter", rel, name, st, top_fd)
            if not stat.S_ISDIR(st.st_mode) or self._skip:
                return
            try:
                child = os.open(name, _DIR_FLAGS, dir_fd=top_fd)
            except OSError:
                yield Event("unreadable", rel, name, st, top_fd)
                return
            try:
                if _identity(os.fstat(child)) != _identity(st):
                    raise HermeticError(f"{rel} changed while it was being read")
                entries = _list(child)
            except BaseException:
                os.close(child)
                raise
            os.close(top_fd)
            top.fd = None
            stack.append(_Frame(child, _identity(st), entries, rel + "/", name, st))
            return
        stack.pop()
        if not stack:
            os.close(top_fd)
            top.fd = None
            return
        parent = stack[-1]
        parent_fd = os.open("..", _DIR_FLAGS, dir_fd=top_fd)
        os.close(top_fd)
        top.fd = None
        parent.fd = parent_fd
        if _identity(os.fstat(parent_fd)) != parent.ident:
            raise HermeticError(f"{parent.rel or '.'} changed while it was being read")
        yield Event("leave", top.rel[:-1], top.name, cast(os.stat_result, top.st), parent_fd)


def walk(root: Path) -> Iterator[tuple[str, os.stat_result]]:
    """Yield `(relative POSIX path, lstat)` for every entry under `root`, sorted, parents first.

    Symlinks are reported, never followed; only real directories are descended into.
    Unreadable directories are reported but not descended into.
    """
    for event in Walker(root):
        if event.kind == "enter":
            yield event.rel, event.st


def delete_at(dir_fd: int | None, name: str | Path, st: os.stat_result | None = None) -> None:
    """Delete `name` (relative to `dir_fd`, or a path if None) and everything below it.

    Read-only and unreadable directories are made writable first. A symlink is removed
    itself; its target is never touched.
    """
    if st is None:
        try:
            st = os.lstat(name, dir_fd=dir_fd)
        except FileNotFoundError:
            return
    if not stat.S_ISDIR(st.st_mode):
        os.unlink(name, dir_fd=dir_fd)
        return
    os.chmod(name, 0o700, dir_fd=dir_fd, follow_symlinks=not _CHMOD_NOFOLLOW)
    walker = Walker(name, dir_fd=dir_fd)
    for event in walker:
        if event.kind == "enter":
            if event.is_dir:
                chmod_at(event.dir_fd, event.name, 0o700)
            else:
                os.unlink(event.name, dir_fd=event.dir_fd)
        elif event.kind == "leave":
            os.rmdir(event.name, dir_fd=event.dir_fd)
        else:
            raise HermeticError(f"cannot delete {name}: {event.rel} is unreadable")
    os.rmdir(name, dir_fd=dir_fd)


def delete_tree(path: Path) -> None:
    """Delete `path` (file, symlink or directory tree, read-only or not) if it exists.

    A symlink is removed itself; its target is never touched.
    """
    try:
        delete_at(None, Path(path))
    except OSError as e:
        raise HermeticError(f"cannot delete {path}: {e.strerror}") from e


def _copy_file_at(src_fd: int, name: str, dst_fd: int) -> None:
    with open_regular(name, "copy", dir_fd=src_fd) as fin:
        mode = 0o755 if os.fstat(fin.fileno()).st_mode & 0o111 else 0o644
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
        out = os.open(name, flags, mode, dir_fd=dst_fd)
        with os.fdopen(out, "wb") as fout:
            shutil.copyfileobj(fin, fout, _CHUNK)
            os.fchmod(fout.fileno(), mode)


def copy_tree(src: Path, dst: Path) -> None:
    """Copy directory `src` to new directory `dst` without following symlinks.

    Regular files are copied (mode 0644 or 0755), symlinks are recreated as symlinks with
    the same target, and any other file type or an unreadable directory is refused.
    """
    src, dst = Path(src), Path(dst)
    if not stat.S_ISDIR(src.lstat().st_mode):
        raise HermeticError(f"cannot copy {src}: not a directory")
    dst.mkdir()
    dst_fd = os.open(dst, _DIR_FLAGS)
    try:
        for event in Walker(src):
            mode = event.st.st_mode
            if event.kind == "unreadable":
                raise HermeticError(f"cannot copy {src}: {event.rel} is unreadable")
            if event.kind == "leave":
                parent = os.open("..", _DIR_FLAGS, dir_fd=dst_fd)
                os.close(dst_fd)
                dst_fd = parent
            elif stat.S_ISDIR(mode):
                os.mkdir(event.name, 0o755, dir_fd=dst_fd)
                child = os.open(event.name, _DIR_FLAGS, dir_fd=dst_fd)
                os.close(dst_fd)
                dst_fd = child
            elif stat.S_ISREG(mode):
                _copy_file_at(event.dir_fd, event.name, dst_fd)
            elif stat.S_ISLNK(mode):
                os.symlink(os.readlink(event.name, dir_fd=event.dir_fd), event.name, dir_fd=dst_fd)
            else:
                raise HermeticError(f"cannot copy {src / event.rel}: special file")
    finally:
        os.close(dst_fd)


def make_read_only(root: Path) -> None:
    """Make every file under `root` 0444 and every directory 0555; symlinks are left alone."""
    for event in Walker(root):
        if event.kind != "enter":
            continue
        if event.is_dir:
            chmod_at(event.dir_fd, event.name, 0o555)
        elif stat.S_ISREG(event.st.st_mode):
            chmod_at(event.dir_fd, event.name, 0o444)
    Path(root).chmod(0o555)

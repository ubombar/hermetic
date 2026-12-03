"""File system helpers. None of them follow symbolic links (SR-2)."""

import hashlib
import os
import shutil
import stat
import tempfile
from collections.abc import Callable
from pathlib import Path

WRITE_BITS = stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH

# Decides whether a path (relative to the copied root, POSIX form) is excluded from a copy.
Exclude = Callable[[str], bool]


def atomic_write_text(path: Path, text: str) -> None:
    """Write `text` to `path` atomically: write a temporary file, then rename it (SR-5)."""
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            os.fchmod(fh.fileno(), 0o644)
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        if os.path.lexists(tmp):
            os.unlink(tmp)
        raise


def copy_tree(src: Path, dst: Path, exclude: Exclude | None = None) -> None:
    """Copy the tree `src` to the new directory `dst` without following symbolic links.

    Symbolic links are copied as links; files other than regular files, directories and
    links (sockets, FIFOs, devices) are skipped.
    """
    os.makedirs(dst)
    for dirpath, dirnames, filenames in os.walk(src, followlinks=False):
        rel_dir = os.path.relpath(dirpath, src)
        rel_dir = "" if rel_dir == "." else rel_dir
        target_dir = Path(dst, rel_dir)
        kept_dirs = []
        for name in sorted(dirnames):
            rel = f"{rel_dir}/{name}" if rel_dir else name
            if exclude and exclude(rel):
                continue
            source = Path(dirpath, name)
            if source.is_symlink():
                os.symlink(os.readlink(source), target_dir / name)
                continue
            os.mkdir(target_dir / name)
            kept_dirs.append(name)
        dirnames[:] = kept_dirs
        for name in sorted(filenames):
            rel = f"{rel_dir}/{name}" if rel_dir else name
            if exclude and exclude(rel):
                continue
            copy_entry(Path(dirpath, name), target_dir / name)


def copy_entry(source: Path, target: Path) -> None:
    """Copy one regular file or symbolic link (as a link); skip anything else."""
    mode = os.lstat(source).st_mode
    if stat.S_ISLNK(mode):
        os.symlink(os.readlink(source), target)
    elif stat.S_ISREG(mode):
        shutil.copy2(source, target, follow_symlinks=False)
        lchmod(target, stat.S_IMODE(mode) | stat.S_IWUSR)


def lchmod(path: str | Path, mode: int) -> None:
    """chmod that never follows a symbolic link; links themselves are left as they are."""
    try:
        os.chmod(path, mode, follow_symlinks=False)
    except NotImplementedError:  # platforms without lchmod (Linux)
        if not os.path.islink(path):
            os.chmod(path, mode)


def _chmod_tree(path: Path, change: Callable[[int], int]) -> None:
    def apply(p: str) -> None:
        mode = os.lstat(p).st_mode
        if not stat.S_ISLNK(mode):
            lchmod(p, change(stat.S_IMODE(mode)))

    if not os.path.lexists(path):
        return
    if os.path.islink(path) or not os.path.isdir(path):
        apply(str(path))
        return
    for dirpath, dirnames, filenames in os.walk(path, topdown=False, followlinks=False):
        for name in filenames + dirnames:
            apply(os.path.join(dirpath, name))
    apply(str(path))


def make_read_only(path: Path, recursive: bool = True) -> None:
    """Freeze: remove every write bit from every file and directory (a-w). Links are untouched."""
    if recursive:
        _chmod_tree(path, lambda mode: mode & ~WRITE_BITS)
    elif os.path.lexists(path) and not os.path.islink(path):
        lchmod(path, stat.S_IMODE(os.lstat(path).st_mode) & ~WRITE_BITS)


def make_writable(path: Path, recursive: bool = True) -> None:
    """Add the owner's write bit to `path` (and everything below it when `recursive`)."""
    if recursive:
        _chmod_tree(path, lambda mode: mode | stat.S_IWUSR)
    elif os.path.lexists(path) and not os.path.islink(path):
        lchmod(path, stat.S_IMODE(os.lstat(path).st_mode) | stat.S_IWUSR)


def remove_tree(path: Path) -> None:
    """Delete a file, link or directory tree, including read-only ones. Missing is fine.

    The entry is examined with lstat right before removal; links are removed, never followed.
    """
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        return
    if not stat.S_ISDIR(mode):
        os.unlink(path)
        return
    make_writable(path)
    shutil.rmtree(path)


def read_small_file(path: Path, limit: int) -> bytes | None:
    """Read a regular file of at most `limit` bytes without following a final link or
    blocking on FIFOs and devices; None if it is anything else or cannot be read."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            return None
        data = os.read(fd, limit + 1)
        return data if len(data) <= limit else None
    except OSError:
        return None
    finally:
        os.close(fd)


def find_links(root: Path, exclude: Exclude | None = None) -> dict[str, str]:
    """Every symbolic link under `root` (not followed), relative POSIX path -> link target."""
    found: dict[str, str] = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        rel_dir = os.path.relpath(dirpath, root)
        rel_dir = "" if rel_dir == "." else rel_dir
        kept = []
        for name in sorted(dirnames) + sorted(filenames):
            rel = f"{rel_dir}/{name}" if rel_dir else name
            if exclude and exclude(rel):
                continue
            full = os.path.join(dirpath, name)
            if os.path.islink(full):
                found[rel] = os.readlink(full)
            elif name in dirnames:
                kept.append(name)
        dirnames[:] = kept
    return dict(sorted(found.items()))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def regular_files(root: Path) -> list[str]:
    """Relative POSIX paths of every regular file under `root`, sorted, without following links."""
    found = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        for name in filenames:
            full = os.path.join(dirpath, name)
            if stat.S_ISREG(os.lstat(full).st_mode):
                found.append(Path(os.path.relpath(full, root)).as_posix())
    return sorted(found)


def hash_tree(root: Path) -> dict[str, str]:
    """SHA-256 of every regular file under `root`, keyed by relative POSIX path."""
    return {rel: sha256_file(root / rel) for rel in regular_files(root)}

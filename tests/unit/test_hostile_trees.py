"""Hostile output trees must not wedge the host (SR-4, FR-RUN-10): depth, size, permissions."""

import os
import stat
import time
from pathlib import Path

import pytest

from hermetic.fsutil import copy_tree, delete_tree, make_read_only, walk
from hermetic.manifest import Manifest, Output
from hermetic.outputs import clean, evaluate

# Paths of 2-byte components at these depths exceed PATH_MAX (1024 on macOS). Creating and
# deleting entries that deep is slow in the macOS kernel itself, so only one test uses 1500.
DEPTH = 600
VERY_DEEP = 1500


def _manifest(*outputs: str) -> Manifest:
    return Manifest(
        "d", "m", (), tuple(Output(o.removesuffix("/"), o.endswith("/")) for o in outputs)
    )


def _make_deep(parent: Path, name: str, depth: int = DEPTH, leaf: str = "leaf.txt") -> None:
    """Create `parent/name/d/d/.../d/<leaf>` without ever using a long path."""
    (parent / name).mkdir()
    fd = os.open(parent / name, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for _ in range(depth):
            os.mkdir("d", dir_fd=fd)
            child = os.open("d", os.O_RDONLY | os.O_DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = child
        out = os.open(leaf, os.O_WRONLY | os.O_CREAT, 0o644, dir_fd=fd)
        os.write(out, b"x")
        os.close(out)
    finally:
        os.close(fd)


def test_very_deep_tree_walk_evaluate_clean_delete(tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    _make_deep(out, "deep", depth=VERY_DEEP)
    entries = list(walk(out / "deep"))
    assert len(entries) == VERY_DEEP + 1
    assert evaluate(out, _manifest("deep/")).complete
    report = clean(out, _manifest("other.txt"))
    assert report.undeclared == ["deep/"] and report.missing == ["other.txt"]
    assert list(walk(out)) == []


def test_deep_tree_walk_and_delete(tmp_path: Path) -> None:
    _make_deep(tmp_path, "deep")
    entries = list(walk(tmp_path / "deep"))
    assert len(entries) == DEPTH + 1
    assert entries[-1][0].endswith("/leaf.txt")
    delete_tree(tmp_path / "deep")
    assert not (tmp_path / "deep").exists()


def test_deep_tree_read_only_then_delete(tmp_path: Path) -> None:
    _make_deep(tmp_path, "deep")
    make_read_only(tmp_path / "deep")
    assert stat.S_IMODE((tmp_path / "deep" / "d").stat().st_mode) == 0o555
    delete_tree(tmp_path / "deep")
    assert not (tmp_path / "deep").exists()


def test_deep_tree_copy(tmp_path: Path) -> None:
    _make_deep(tmp_path, "deep")
    copy_tree(tmp_path / "deep", tmp_path / "copy")
    assert [r for r, _ in walk(tmp_path / "copy")] == [r for r, _ in walk(tmp_path / "deep")]
    delete_tree(tmp_path / "copy")
    delete_tree(tmp_path / "deep")


def test_fr_run_10_deep_undeclared_tree_cleaned(tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    (out / "result.txt").write_text("r")
    _make_deep(out, "junk")
    report = evaluate(out, _manifest("result.txt"))
    assert report.complete and report.undeclared == ["junk/"]
    report = clean(out, _manifest("result.txt"))
    assert report.complete
    assert [r for r, _ in walk(out)] == ["result.txt"]


def test_fr_run_9_deep_declared_directory_output(tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    _make_deep(out, "figures")
    report = clean(out, _manifest("figures/"))
    assert report.complete and len(report.files) == 1
    assert (out / "figures").is_dir()
    delete_tree(out)


def test_sr4_deep_symlink_inside_declared_directory(tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    _make_deep(out, "figures")
    fd = os.open(out / "figures", os.O_RDONLY | os.O_DIRECTORY)
    for _ in range(DEPTH):
        child = os.open("d", os.O_RDONLY | os.O_DIRECTORY, dir_fd=fd)
        os.close(fd)
        fd = child
    os.symlink("/etc/passwd", "leak", dir_fd=fd)
    os.close(fd)
    report = clean(out, _manifest("figures/"))
    assert "figures/" in report.invalid and "symlink" in report.invalid["figures/"]
    assert list(walk(out)) == []


def test_many_files_evaluate_and_clean_quickly(tmp_path: Path) -> None:
    out = tmp_path / "out"
    for top in ("junk", "figures"):
        for i in range(25):
            d = out / top / f"d{i}"
            d.mkdir(parents=True)
            for j in range(1000):
                (d / f"f{j}").write_bytes(b"")
    start = time.monotonic()
    report = evaluate(out, _manifest("figures/"))
    report = clean(out, _manifest("figures/"))
    elapsed = time.monotonic() - start
    assert report.complete and report.undeclared == ["junk/"]
    assert len(report.files) == 25_000
    assert not (out / "junk").exists()
    print(f"evaluate+clean of 50k files: {elapsed:.2f}s")
    assert elapsed < 5, elapsed


def test_unreadable_directory_inside_declared_output_is_invalid(tmp_path: Path) -> None:
    out = tmp_path / "out"
    (out / "figures" / "locked").mkdir(parents=True)
    (out / "figures" / "locked").chmod(0o000)
    report = clean(out, _manifest("figures/"))
    assert "unreadable" in report.invalid["figures/"]
    assert list(walk(out)) == []


def test_unreadable_undeclared_directory_is_removed(tmp_path: Path) -> None:
    out = tmp_path / "out"
    (out / "a" / "locked").mkdir(parents=True)
    (out / "a" / "locked" / "f").write_text("x")
    (out / "a" / "locked").chmod(0o000)
    (out / "a" / "keep.txt").write_text("k")
    report = clean(out, _manifest("a/keep.txt"))
    assert report.complete and report.undeclared == ["a/locked/"]
    assert [r for r, _ in walk(out)] == ["a", "a/keep.txt"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores permissions")
def test_unreadable_ancestor_of_declared_output(tmp_path: Path) -> None:
    out = tmp_path / "out"
    (out / "a").mkdir(parents=True)
    (out / "a" / "r.csv").write_text("x")
    (out / "a").chmod(0o000)
    report = clean(out, _manifest("a/r.csv"))
    assert report.missing == ["a/r.csv"] and report.undeclared == ["a/"]
    assert list(walk(out)) == []

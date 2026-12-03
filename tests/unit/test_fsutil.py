"""fsutil.py: atomic writes, safe walking, copying, hashing and deletion (SR-4, NFR-4)."""

import hashlib
import os
import stat
from pathlib import Path

import pytest

from hermetic.errors import HermeticError
from hermetic.fsutil import (
    atomic_write_text,
    copy_tree,
    delete_tree,
    make_read_only,
    read_text_nofollow,
    read_yaml,
    sha256_file,
    walk,
    write_yaml,
)


def _mode(p: Path) -> int:
    return stat.S_IMODE(p.lstat().st_mode)


def test_atomic_write_replaces_and_leaves_no_temp(tmp_path: Path) -> None:
    target = tmp_path / "f.txt"
    target.write_text("old")
    atomic_write_text(target, "new")
    assert target.read_text() == "new"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["f.txt"]
    atomic_write_text(tmp_path / "secret", "x", mode=0o600)
    assert _mode(tmp_path / "secret") == 0o600


def test_atomic_write_replaces_symlink_not_target(tmp_path: Path) -> None:
    """SR-4: writing over a symlink replaces the link, never writes through it."""
    victim = tmp_path / "victim"
    victim.write_text("keep")
    (tmp_path / "link").symlink_to(victim)
    atomic_write_text(tmp_path / "link", "new")
    assert victim.read_text() == "keep"
    assert not (tmp_path / "link").is_symlink()


def test_nfr_4_yaml_roundtrip_keeps_order(tmp_path: Path) -> None:
    data = {"zeta": 1, "alpha": [1, 2], "text": "ünïcode"}
    write_yaml(tmp_path / "x.yml", data)
    text = (tmp_path / "x.yml").read_text()
    assert text.index("zeta") < text.index("alpha")
    assert "ünïcode" in text
    assert read_yaml(tmp_path / "x.yml") == data


def test_sr4_read_refuses_symlink(tmp_path: Path) -> None:
    (tmp_path / "real").write_text("data")
    (tmp_path / "link").symlink_to(tmp_path / "real")
    assert read_text_nofollow(tmp_path / "real") == "data"
    with pytest.raises(HermeticError):
        read_text_nofollow(tmp_path / "link")
    with pytest.raises(HermeticError):
        read_yaml(tmp_path / "link")
    with pytest.raises(HermeticError):
        read_text_nofollow(tmp_path)


def test_sr4_sha256_regular_files_only(tmp_path: Path) -> None:
    data = b"hello" * 100_000
    (tmp_path / "f").write_bytes(data)
    assert sha256_file(tmp_path / "f") == (hashlib.sha256(data).hexdigest(), len(data))
    (tmp_path / "link").symlink_to(tmp_path / "f")
    with pytest.raises(HermeticError):
        sha256_file(tmp_path / "link")
    os.mkfifo(tmp_path / "fifo")
    with pytest.raises(HermeticError):
        sha256_file(tmp_path / "fifo")


def test_sr4_walk_reports_symlinks_without_following(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret").write_text("s")
    root = tmp_path / "root"
    (root / "d").mkdir(parents=True)
    (root / "d" / "f").write_text("x")
    (root / "dirlink").symlink_to(outside)
    (root / "a").write_text("a")
    entries = dict(walk(root))
    assert list(entries) == ["a", "d", "d/f", "dirlink"]
    assert stat.S_ISLNK(entries["dirlink"].st_mode)
    with pytest.raises(HermeticError):
        list(walk(root / "dirlink"))


def test_sr4_copy_tree_recreates_symlinks_and_never_follows(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret").write_text("s")
    src = tmp_path / "src"
    (src / "sub").mkdir(parents=True)
    (src / "sub" / "data.txt").write_text("data")
    (src / "run.sh").write_text("#!/bin/sh\n")
    (src / "run.sh").chmod(0o700)
    (src / "link").symlink_to(outside)
    (src / "flink").symlink_to(outside / "secret")
    dst = tmp_path / "dst"
    copy_tree(src, dst)
    assert (dst / "sub" / "data.txt").read_text() == "data"
    assert _mode(dst / "run.sh") == 0o755
    assert _mode(dst / "sub" / "data.txt") == 0o644
    assert (dst / "link").is_symlink() and (dst / "link").readlink() == outside
    assert (dst / "flink").is_symlink()
    assert [rel for rel, _ in walk(dst)] == ["flink", "link", "run.sh", "sub", "sub/data.txt"]


def test_sr4_copy_tree_refuses_special_files_and_existing_target(tmp_path: Path) -> None:
    src = tmp_path / "src"
    src.mkdir()
    os.mkfifo(src / "fifo")
    with pytest.raises(HermeticError, match="special"):
        copy_tree(src, tmp_path / "dst")
    (tmp_path / "exists").mkdir()
    with pytest.raises(FileExistsError):
        copy_tree(tmp_path / "exists", tmp_path / "exists")
    (tmp_path / "srclink").symlink_to(src)
    with pytest.raises(HermeticError):
        copy_tree(tmp_path / "srclink", tmp_path / "dst2")


def test_make_read_only_and_delete_tree(tmp_path: Path) -> None:
    root = tmp_path / "t"
    (root / "a" / "b").mkdir(parents=True)
    (root / "a" / "b" / "f").write_text("x")
    (root / "g").write_text("y")
    target = tmp_path / "target"
    target.write_text("keep")
    (root / "a" / "link").symlink_to(target)
    make_read_only(root)
    assert _mode(root) == 0o555
    assert _mode(root / "a" / "b") == 0o555
    assert _mode(root / "a" / "b" / "f") == 0o444
    assert _mode(target) == 0o644  # symlink target untouched
    with pytest.raises(PermissionError):
        (root / "new").write_text("z")
    delete_tree(root)
    assert not root.exists()
    assert target.read_text() == "keep"


def test_sr4_delete_tree_removes_symlink_not_target(tmp_path: Path) -> None:
    target = tmp_path / "dir"
    target.mkdir()
    (target / "f").write_text("keep")
    (tmp_path / "link").symlink_to(target)
    delete_tree(tmp_path / "link")
    assert not (tmp_path / "link").is_symlink()
    assert (target / "f").read_text() == "keep"
    delete_tree(tmp_path / "missing")  # no error
    (tmp_path / "file").write_text("x")
    delete_tree(tmp_path / "file")
    assert not (tmp_path / "file").exists()


def test_delete_tree_handles_unreadable_dirs(tmp_path: Path) -> None:
    root = tmp_path / "t"
    (root / "locked").mkdir(parents=True)
    (root / "locked" / "f").write_text("x")
    (root / "locked").chmod(0o000)
    delete_tree(root)
    assert not root.exists()

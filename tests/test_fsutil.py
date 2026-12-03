import os
import stat

from hermetic.fsutil import (
    atomic_write_text,
    copy_tree,
    hash_tree,
    make_read_only,
    make_writable,
    remove_tree,
    sha256_file,
)


def _writable(path) -> bool:
    return bool(os.lstat(path).st_mode & 0o222)


def test_atomic_write_replaces_without_leftovers_sr_5(tmp_path):
    target = tmp_path / "meta.yml"
    atomic_write_text(target, "a")
    atomic_write_text(target, "b")
    assert target.read_text() == "b"
    assert os.listdir(tmp_path) == ["meta.yml"]


def test_copy_tree_does_not_follow_symlinks_sr_2(tmp_path):
    src, outside = tmp_path / "src", tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("secret")
    (src / "sub").mkdir(parents=True)
    (src / "sub" / "f.txt").write_text("f")
    (src / "link_file").symlink_to(outside / "secret.txt")
    (src / "link_dir").symlink_to(outside)
    copy_tree(src, tmp_path / "dst")
    dst = tmp_path / "dst"
    assert (dst / "sub" / "f.txt").read_text() == "f"
    assert (dst / "link_file").is_symlink()
    assert (dst / "link_dir").is_symlink()
    assert os.readlink(dst / "link_dir") == str(outside)
    assert not (dst / "link_dir" / "secret.txt").is_symlink()  # resolved only via the link


def test_copy_tree_exclusion(tmp_path):
    src = tmp_path / "src"
    (src / "skip").mkdir(parents=True)
    (src / "skip" / "x").write_text("x")
    (src / "keep.txt").write_text("k")
    copy_tree(src, tmp_path / "dst", exclude=lambda rel: rel.split("/")[0] == "skip")
    assert sorted(os.listdir(tmp_path / "dst")) == ["keep.txt"]


def test_hash_tree_skips_symlinks_sr_2(tmp_path):
    (tmp_path / "a.txt").write_text("a")
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "b.txt").write_text("b")
    (tmp_path / "ln").symlink_to(tmp_path / "a.txt")
    hashes = hash_tree(tmp_path)
    assert sorted(hashes) == ["a.txt", "d/b.txt"]
    assert hashes["a.txt"] == sha256_file(tmp_path / "a.txt")
    assert hashes["a.txt"] == "ca978112ca1bbdcafac231b39a23dc4da786eff8147c4e72b9807785afee48bb"


def test_make_read_only_freezes_tree_but_not_link_targets_fr_freeze_1(tmp_path):
    tree, outside = tmp_path / "tree", tmp_path / "outside.txt"
    (tree / "d").mkdir(parents=True)
    (tree / "d" / "f").write_text("f")
    (tree / "run.sh").write_text("x")
    os.chmod(tree / "run.sh", 0o755)
    outside.write_text("o")
    (tree / "ln").symlink_to(outside)
    make_read_only(tree)
    for p in (tree, tree / "d", tree / "d" / "f", tree / "run.sh"):
        assert not _writable(p), p
    assert stat.S_IMODE(os.stat(tree / "run.sh").st_mode) == 0o555
    assert _writable(outside)
    make_writable(tree)
    assert _writable(tree / "d" / "f")


def test_remove_tree_handles_read_only(tmp_path):
    tree = tmp_path / "tree"
    (tree / "d").mkdir(parents=True)
    (tree / "d" / "f").write_text("f")
    make_read_only(tree)
    remove_tree(tree)
    assert not tree.exists()
    remove_tree(tree)  # missing is fine


def test_remove_tree_removes_link_not_target(tmp_path):
    target = tmp_path / "target"
    target.mkdir()
    (target / "keep").write_text("k")
    (tmp_path / "ln").symlink_to(target)
    remove_tree(tmp_path / "ln")
    assert (target / "keep").exists()


def test_chmod_never_follows_links(tmp_path):
    target = tmp_path / "target.txt"
    target.write_text("t")
    link = tmp_path / "ln"
    link.symlink_to(target)
    make_read_only(link, recursive=False)
    make_read_only(link)
    assert _writable(target)
    os.chmod(target, 0o444)
    make_writable(link, recursive=False)
    make_writable(link)
    assert not _writable(target)


def test_read_small_file(tmp_path):
    from hermetic.fsutil import read_small_file

    (tmp_path / "f").write_text("abc")
    assert read_small_file(tmp_path / "f", 10) == b"abc"
    assert read_small_file(tmp_path / "f", 2) is None
    os.mkfifo(tmp_path / "fifo")
    assert read_small_file(tmp_path / "fifo", 10) is None
    (tmp_path / "ln").symlink_to(tmp_path / "f")
    assert read_small_file(tmp_path / "ln", 10) is None
    assert read_small_file(tmp_path / "missing", 10) is None


def test_find_links(tmp_path):
    from hermetic.fsutil import find_links

    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "ln").symlink_to("../x")
    (tmp_path / "dl").symlink_to("d")
    (tmp_path / "skip").mkdir()
    (tmp_path / "skip" / "ln").symlink_to("/")
    assert find_links(tmp_path, lambda rel: rel == "skip") == {"d/ln": "../x", "dl": "d"}

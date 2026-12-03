"""gitops.export_tree and tree_listing (DESIGN 6.3; SR-3, SR-4)."""

import stat
import subprocess
from pathlib import Path

import pytest

from hermetic import gitops
from hermetic.errors import HermeticError
from hermetic.fsutil import walk
from tests.unit.helpers import GIT_ENV, commit_all, git, make_repo


def _mode(p: Path) -> int:
    return stat.S_IMODE(p.lstat().st_mode)


def test_export_files_modes_and_symlinks(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "ws")
    (repo / "pkg" / "sub").mkdir(parents=True)
    (repo / "pkg" / "sub" / "mod.py").write_text("x = 1\n")
    (repo / "run.sh").write_text("#!/bin/sh\n")
    (repo / "run.sh").chmod(0o755)
    (repo / "data.bin").write_bytes(bytes(range(256)) * 5000)
    (repo / "passwd").symlink_to("/etc/passwd")
    (repo / "up").symlink_to("../../outside")
    head = commit_all(repo, "more")
    dest = tmp_path / "code"
    gitops.export_tree(gitops.workspace_args(repo), head, dest)
    assert (dest / "pkg" / "sub" / "mod.py").read_text() == "x = 1\n"
    assert _mode(dest / "run.sh") == 0o755
    assert _mode(dest / "main.py") == 0o644
    assert (dest / "data.bin").read_bytes() == bytes(range(256)) * 5000
    assert (dest / "passwd").is_symlink() and str((dest / "passwd").readlink()) == "/etc/passwd"
    assert str((dest / "up").readlink()) == "../../outside"
    assert not (tmp_path / "outside").exists()
    rels = [r for r, _ in walk(dest)]
    assert ".git" not in rels and "manifest.yml" in rels


def test_export_refuses_submodules(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "ws")
    head = git(repo, "rev-parse", "HEAD")
    git(repo, "update-index", "--add", "--cacheinfo", f"160000,{head},sub")
    git(repo, "commit", "-q", "-m", "submodule")
    with pytest.raises(HermeticError, match="submodule"):
        gitops.export_tree(gitops.workspace_args(repo), "HEAD", tmp_path / "code")


def test_sr4_export_never_writes_through_a_symlinked_directory(tmp_path: Path) -> None:
    """A symlink `A` plus a file `a/x`: on a case-insensitive file system `a` resolves to the
    symlink; export must refuse rather than write into the symlink's target."""
    outside = tmp_path / "outside"
    outside.mkdir()
    repo = make_repo(tmp_path / "ws")
    target_blob = _blob(repo, str(outside))
    file_blob = _blob(repo, "pwned\n")
    git(repo, "update-index", "--add", "--cacheinfo", f"120000,{target_blob},A")
    git(repo, "update-index", "--add", "--cacheinfo", f"100644,{file_blob},a/x")
    git(repo, "commit", "-q", "-m", "trick")
    dest = tmp_path / "code"
    case_insensitive = (tmp_path / "OUTSIDE").exists()
    if case_insensitive:
        with pytest.raises(HermeticError, match="not a directory"):
            gitops.export_tree(gitops.workspace_args(repo), "HEAD", dest)
    else:
        gitops.export_tree(gitops.workspace_args(repo), "HEAD", dest)
        assert (dest / "a" / "x").read_text() == "pwned\n"
    assert list(outside.iterdir()) == []


def _blob(repo: Path, content: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "hash-object", "-w", "--stdin"],
        input=content, env=GIT_ENV, capture_output=True, text=True, check=True,
    ).stdout.strip()  # fmt: skip


@pytest.mark.parametrize(
    "path", ["", "/abs", "a//b", "a/./b", "../x", "a/..", ".git/config", "x/.GIT/hooks"]
)
def test_sr3_tree_paths_validated(path: str) -> None:
    assert gitops.tree_path_problem(path) is not None


def test_tree_path_ok() -> None:
    assert gitops.tree_path_problem("src/a,b:c.py") is None


def test_export_into_existing_directory_refused(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "ws")
    (tmp_path / "code").mkdir()
    with pytest.raises(FileExistsError):
        gitops.export_tree(gitops.workspace_args(repo), "HEAD", tmp_path / "code")


def test_tree_listing(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "ws")
    lines = gitops.tree_listing(gitops.workspace_args(repo), "HEAD")
    assert any(line.startswith("100644 blob ") and line.endswith("\tmain.py") for line in lines)
    assert len(lines) == 6


def test_read_blob(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "ws")
    args = gitops.workspace_args(repo)
    assert gitops.read_blob(args, "HEAD", "manifest.yml", 10_000)
    assert gitops.read_blob(args, "HEAD", "manifest.yml", 10) is None
    assert gitops.read_blob(args, "HEAD", "missing.txt", 10_000) is None


def _commit_tree(repo: Path, entries: list[tuple[str, str, str]]) -> str:
    """Commit a flat tree of (mode, blob content, name) entries; return the commit."""
    lines = "".join(
        f"{mode} blob {_blob(repo, content)}\t{name}\n" for mode, content, name in entries
    )
    tree = subprocess.run(
        ["git", "-C", str(repo), "mktree"], input=lines, env=GIT_ENV,
        capture_output=True, text=True, check=True,
    ).stdout.strip()  # fmt: skip
    return git(repo, "commit-tree", tree, "-m", "crafted")


def test_symlink_target_with_nul_byte_fails_cleanly(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "ws")
    commit = _commit_tree(repo, [("120000", "a\0b", "link")])
    with pytest.raises(HermeticError, match="cannot export link"):
        gitops.export_tree(gitops.workspace_args(repo), commit, tmp_path / "code")


def test_long_symlink_target_rejected_before_reading(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "ws")
    commit = _commit_tree(repo, [("120000", "x" * 5000, "link")])
    with pytest.raises(HermeticError, match="longer than 4096"):
        gitops.export_tree(gitops.workspace_args(repo), commit, tmp_path / "code")


def test_case_collision_refused_or_kept_distinct(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "ws")
    commit = _commit_tree(repo, [("100644", "upper", "README"), ("100644", "lower", "readme")])
    dest = tmp_path / "code"
    if (tmp_path / "WS").exists():  # case-insensitive file system
        with pytest.raises(HermeticError, match="already exists"):
            gitops.export_tree(gitops.workspace_args(repo), commit, dest)
    else:
        gitops.export_tree(gitops.workspace_args(repo), commit, dest)
        assert (dest / "readme").read_text() == "lower"


def test_export_limits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = make_repo(tmp_path / "ws")
    monkeypatch.setattr(gitops, "MAX_TREE_ENTRIES", 3)
    with pytest.raises(HermeticError, match="more than 3 files"):
        gitops.export_tree(gitops.workspace_args(repo), "HEAD", tmp_path / "a")
    monkeypatch.setattr(gitops, "MAX_TREE_ENTRIES", 1000)
    monkeypatch.setattr(gitops, "MAX_EXPORT_BYTES", 100)
    with pytest.raises(HermeticError, match="more than the limit of 100"):
        gitops.export_tree(gitops.workspace_args(repo), "HEAD", tmp_path / "b")

from pathlib import Path

from conftest import commit_all, sh

from hermetic import git


def test_dirty_paths_lists_untracked_modified_and_renamed(git_repo: Path):
    (git_repo / "a.txt").write_text("a")
    (git_repo / "b.txt").write_text("b")
    commit_all(git_repo)
    assert git.dirty_paths(git_repo) == []
    (git_repo / "a.txt").write_text("changed")
    sh(git_repo, "git", "mv", "b.txt", "c.txt")
    (git_repo / "dir").mkdir()
    (git_repo / "dir" / "new file.txt").write_text("n")
    assert sorted(git.dirty_paths(git_repo)) == ["a.txt", "c.txt", "dir/new file.txt"]


def test_exists_in_head_and_last_commit(git_repo: Path):
    (git_repo / "x").mkdir()
    (git_repo / "x" / "f").write_text("1")
    assert not git.exists_in_head(git_repo, "x")
    commit_all(git_repo)
    assert git.exists_in_head(git_repo, "x")
    assert git.last_commit(git_repo, "x") == git.head(git_repo)

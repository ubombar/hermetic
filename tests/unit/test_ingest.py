"""ingest.py: README 4.7 / DESIGN 5 (FR-ING-1 to FR-ING-7) and recovery (DESIGN 7.4, SR-9)."""

import os
import re
import subprocess
from pathlib import Path

import pytest

from hermetic import gitops, ingest, state
from hermetic.paths import Project
from tests.unit.helpers import GIT_ENV, commit_all, git, make_repo, make_task


@pytest.fixture
def demo(project: Project) -> Project:
    make_task(project, "demo")
    return project


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return make_repo(tmp_path / "agent_ws")


def _drop(project: Project, repo: Path, version: str, task: str = "demo", *revs: str) -> str:
    target = project.drop_entry(task, f"{version}.bundle")
    git(repo, "bundle", "create", "-q", str(target), *(revs or ("HEAD",)))
    return git(repo, "rev-parse", "HEAD")


def _invalid(project: Project, task: str = "demo") -> list[Path]:
    root = project.state_root(task, "rejected")
    return sorted(p for p in root.iterdir() if p.name.startswith("invalid_"))


def _refs(project: Project) -> str:
    return gitops.git([*gitops.mirror_args(project.mirror), "for-each-ref"]).stdout


def test_fr_ing_4_5_valid_bundle_ingested(demo: Project, repo: Path) -> None:
    head = _drop(demo, repo, "v1")
    report = ingest.run(demo)
    assert report.ingested == [("demo", "v1")] and report.rejected == []
    sub = state.get(demo, "demo", "v1", state="waiting")
    status = sub.status()
    assert status.commit == head and status.run_status == "not_run"
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", status.submitted)
    assert status.reason is None and status.decided is None
    assert sub.paths.bundle.is_file()
    assert list(demo.drop_dir("demo").iterdir()) == []
    assert f"{head} commit\trefs/hermetic/demo/v1" in _refs(demo)


def _assert_rejected(
    project: Project, version: str, fragment: str, *, duplicate: bool = False
) -> Path:
    invalid = _invalid(project)
    assert len(invalid) == 1
    assert re.fullmatch(rf"invalid_\d{{8}}T\d{{6}}Z_{version}", invalid[0].name)
    assert (invalid[0] / f"{version}.bundle").is_file()
    reason = (invalid[0] / "reason.txt").read_text()
    assert fragment in reason and reason.endswith("\n") and reason.count("\n") == 1
    assert list(project.drop_dir("demo").iterdir()) == []
    assert (state.find(project, "demo", version) is not None) == duplicate
    assert not project.waiting_tmp("demo", version).exists()
    return invalid[0]


def test_fr_ing_3_thin_bundle_rejected(demo: Project, repo: Path) -> None:
    (repo / "main.py").write_text("print(2)\n")
    commit_all(repo, "second")
    _drop(demo, repo, "v1", "demo", "HEAD~1..HEAD")
    report = ingest.run(demo)
    assert report.ingested == [] and report.rejected[0][2].startswith("bundle has 1 prerequisite")
    _assert_rejected(demo, "v1", "prerequisite")
    assert _refs(demo) == ""


def test_fr_ing_3_two_heads_rejected(demo: Project, repo: Path) -> None:
    _drop(demo, repo, "v1", "demo", "main", "HEAD")
    ingest.run(demo)
    _assert_rejected(demo, "v1", "2 heads")


@pytest.mark.parametrize(
    ("content", "fragment"),
    [
        (b"garbage", "bad signature"),
        (b"# v2 git bundle\n" + b"a" * 40 + b" HEAD\n", "not terminated"),
        (b"", "bad signature"),
    ],
)
def test_as_13_garbage_and_truncated_rejected(demo: Project, content: bytes, fragment: str) -> None:
    demo.drop_entry("demo", "v99.bundle").write_bytes(content)
    ingest.run(demo)
    _assert_rejected(demo, "v99", fragment)


def test_fr_ing_4_valid_header_corrupt_pack_rejected(demo: Project, repo: Path) -> None:
    _drop(demo, repo, "v1")
    path = demo.drop_entry("demo", "v1.bundle")
    data = path.read_bytes()
    path.write_bytes(data[: len(data) - 30])
    ingest.run(demo)
    _assert_rejected(demo, "v1", "fetch failed")
    assert _refs(demo) == ""


def test_fr_ing_3_duplicate_version_rejected(demo: Project, repo: Path) -> None:
    first = _drop(demo, repo, "v1")
    ingest.run(demo)
    (repo / "main.py").write_text("print(2)\n")
    commit_all(repo, "second")
    _drop(demo, repo, "v1")
    report = ingest.run(demo)
    assert report.rejected == [("demo", "v1.bundle", "duplicate version")]
    _assert_rejected(demo, "v1", "duplicate version", duplicate=True)
    assert state.get(demo, "demo", "v1").status().commit == first
    assert f"{first} commit\trefs/hermetic/demo/v1" in _refs(demo)


def test_fr_ing_2_only_regular_files_named_vN_bundle(demo: Project, repo: Path) -> None:
    drop = demo.drop_dir("demo")
    _drop(demo, repo, "v1")
    (drop / "v1.bundle").rename(drop / "elsewhere.bin")
    (drop / "v1.bundle").symlink_to(drop / "elsewhere.bin")
    (drop / ".submit-abc.tmp").write_bytes(b"partial")
    (drop / "v2.bundle.tmp").write_bytes(b"partial")
    (drop / "v02.bundle").write_bytes(b"x")
    (drop / "v0.bundle").write_bytes(b"x")
    (drop / "v3.bundle").mkdir()
    report = ingest.run(demo)
    assert report.ingested == [] and report.rejected == [] and report.errors == []
    assert sorted(p.name for p in drop.iterdir()) == [
        ".submit-abc.tmp", "elsewhere.bin", "v0.bundle", "v02.bundle", "v1.bundle",
        "v2.bundle.tmp", "v3.bundle",
    ]  # fmt: skip
    assert state.list_all(demo) == []


def test_as_13_one_bad_file_never_stops_others(demo: Project, repo: Path) -> None:
    demo.drop_entry("demo", "v1.bundle").write_bytes(b"garbage")
    head = _drop(demo, repo, "v2")
    make_task(demo, "other")
    demo.drop_entry("other", "v5.bundle").write_bytes(b"also garbage")
    _drop(demo, repo, "v6", "other")
    report = ingest.run(demo)
    assert report.ingested == [("demo", "v2"), ("other", "v6")]
    assert [(t, f) for t, f, _ in report.rejected] == [
        ("demo", "v1.bundle"),
        ("other", "v5.bundle"),
    ]
    assert state.get(demo, "demo", "v2").status().commit == head


def test_fr_ing_7_ingest_never_reads_workspace(demo: Project, repo: Path) -> None:
    """The task's workspace is never touched: make it unreadable and ingest still works."""
    _drop(demo, repo, "v1")
    workspace = demo.workspace("demo")
    (workspace / ".git").mkdir()
    (workspace / ".git" / "config").write_text("[core]\n\thooksPath = /tmp/evil\n")
    workspace.chmod(0o000)
    try:
        assert ingest.run(demo).ingested == [("demo", "v1")]
    finally:
        workspace.chmod(0o755)


def test_invalid_dir_names_unique(demo: Project) -> None:
    for _ in range(3):
        demo.drop_entry("demo", "v1.bundle").write_bytes(b"garbage")
        ingest.run(demo)
    names = [p.name for p in _invalid(demo)]
    assert len(set(names)) == 3


def test_sr9_recover_completes_ingest_with_status(demo: Project, repo: Path) -> None:
    _drop(demo, repo, "v1")
    ingest.run(demo)
    final = demo.submission("demo", "waiting", "v1").root
    final.rename(demo.waiting_tmp("demo", "v1"))
    actions = ingest.recover(demo)
    assert actions == ["demo v1: completed interrupted ingest"]
    assert state.get(demo, "demo", "v1", state="waiting")


def test_sr9_recover_undoes_ingest_without_status(demo: Project, repo: Path) -> None:
    head = _drop(demo, repo, "v1")
    tmp = demo.waiting_tmp("demo", "v1")
    tmp.mkdir()
    demo.drop_entry("demo", "v1.bundle").rename(tmp / "bundle")
    assert ingest.recover(demo) == ["demo v1: undid interrupted ingest"]
    assert not tmp.exists()
    assert demo.drop_entry("demo", "v1.bundle").is_file()
    ingest.run(demo)
    assert state.get(demo, "demo", "v1").status().commit == head


def test_sr9_recover_with_conflicting_drop_file(demo: Project, repo: Path) -> None:
    _drop(demo, repo, "v1")
    tmp = demo.waiting_tmp("demo", "v1")
    tmp.mkdir()
    (tmp / "bundle").write_bytes(b"old")
    ingest.recover(demo)
    assert not tmp.exists()
    assert _invalid(demo) == []  # the copy is discarded; the original is ingested again
    assert demo.drop_entry("demo", "v1.bundle").is_file()
    assert ingest.run(demo).ingested == [("demo", "v1")]


def test_recover_nothing_to_do(demo: Project) -> None:
    assert ingest.recover(demo) == []


def test_ingest_copies_so_hard_links_cannot_change_the_stored_bundle(
    demo: Project, repo: Path, tmp_path: Path
) -> None:
    """SHOULD 3: the stored bundle is a new host file, not the agent's inode."""
    outside = tmp_path / "agent_file.bundle"
    git(repo, "bundle", "create", "-q", str(outside), "HEAD")
    os.link(outside, demo.drop_entry("demo", "v1.bundle"))
    assert ingest.run(demo).ingested == [("demo", "v1")]
    stored = state.get(demo, "demo", "v1").paths.bundle
    original = stored.read_bytes()
    assert stored.stat().st_ino != outside.stat().st_ino
    outside.write_bytes(b"rewritten by the agent")
    assert stored.read_bytes() == original
    assert outside.stat().st_nlink == 1  # the drop link was removed


def test_fr_ing_2_symlink_swapped_in_after_listing_is_ignored(
    demo: Project, repo: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    real = tmp_path / "real.bundle"
    git(repo, "bundle", "create", "-q", str(real), "HEAD")
    link = demo.drop_entry("demo", "v1.bundle")
    link.symlink_to(real)
    monkeypatch.setattr(ingest, "_drop_entries", lambda project, task: [(1, link)])
    report = ingest.run(demo)
    assert report.ingested == [] and report.rejected == [] and report.errors == []
    assert link.is_symlink() and not demo.waiting_tmp("demo", "v1").exists()


def test_bundle_size_limit(demo: Project, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ingest, "MAX_BUNDLE_BYTES", 100)
    _drop(demo, repo, "v1")
    ingest.run(demo)
    _assert_rejected(demo, "v1", "larger than 100 bytes")


def _blob(repo: Path, content: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "hash-object", "-w", "--stdin"],
        input=content, env=GIT_ENV, capture_output=True, text=True, check=True,
    ).stdout.strip()  # fmt: skip


@pytest.mark.parametrize("name", [".git", ".GIT", ".Git"])
def test_fr_ing_4_fsck_rejects_dotgit_tree_entries(demo: Project, repo: Path, name: str) -> None:
    blob = _blob(repo, "[core]\n\thooksPath = /tmp/evil\n")
    sub = subprocess.run(
        ["git", "-C", str(repo), "mktree"], input=f"100644 blob {blob}\tconfig\n",
        env=GIT_ENV, capture_output=True, text=True, check=True,
    ).stdout.strip()  # fmt: skip
    tree = subprocess.run(
        ["git", "-C", str(repo), "mktree"], input=f"040000 tree {sub}\t{name}\n",
        env=GIT_ENV, capture_output=True, text=True, check=True,
    ).stdout.strip()  # fmt: skip
    commit = git(repo, "commit-tree", tree, "-m", "evil")
    git(repo, "update-ref", "refs/heads/evil", commit)
    _drop(demo, repo, "v1", "demo", "evil")
    report = ingest.run(demo)
    assert report.ingested == [] and report.errors == []
    _assert_rejected(demo, "v1", "fetch failed")
    assert _refs(demo) == ""


def test_fr_ing_4_sha256_bundle_rejected_by_sha1_mirror(demo: Project, tmp_path: Path) -> None:
    repo = tmp_path / "sha256"
    repo.mkdir()
    git(repo, "init", "-q", "--object-format=sha256")
    (repo / "f").write_text("x")
    commit_all(repo, "c")
    _drop(demo, repo, "v1")
    header = demo.drop_entry("demo", "v1.bundle").read_bytes()[:200]
    assert header.startswith(b"# v3 git bundle\n@object-format=sha256\n")
    ingest.run(demo)
    _assert_rejected(demo, "v1", "fetch failed")


def test_host_failure_leaves_drop_file_in_place(demo: Project, repo: Path) -> None:
    """SHOULD 7: a broken mirror is a host problem, not a bad bundle."""
    _drop(demo, repo, "v1")
    (demo.mirror / "HEAD").unlink()
    report = ingest.run(demo)
    assert report.ingested == [] and report.rejected == []
    assert "host mirror" in report.errors[0] and "will retry" in report.errors[0]
    assert demo.drop_entry("demo", "v1.bundle").is_file()
    assert _invalid(demo) == [] and not demo.waiting_tmp("demo", "v1").exists()


def test_stale_ref_lock_is_a_host_failure(demo: Project, repo: Path) -> None:
    _drop(demo, repo, "v1")
    lock = demo.mirror / "refs" / "hermetic" / "demo" / "v1.lock"
    lock.parent.mkdir(parents=True)
    lock.write_text("")
    report = ingest.run(demo)
    assert report.rejected == [] and len(report.errors) == 1
    assert demo.drop_entry("demo", "v1.bundle").is_file()
    lock.unlink()
    assert ingest.run(demo).ingested == [("demo", "v1")]


def test_sr9_recover_undo_deletes_mirror_ref(demo: Project, repo: Path) -> None:
    _drop(demo, repo, "v1")
    ingest.run(demo)
    sub = state.get(demo, "demo", "v1")
    (sub.paths.status).unlink()
    sub.paths.root.rename(demo.waiting_tmp("demo", "v1"))
    assert "undid" in ingest.recover(demo)[0]
    assert _refs(demo) == ""
    assert demo.drop_entry("demo", "v1.bundle").is_file()


def test_sr9_recover_interrupted_rejection(demo: Project) -> None:
    rejected = demo.state_root("demo", "rejected")
    with_reason = rejected / ".invalid_20261203T101500Z_v1.tmp"
    with_reason.mkdir()
    (with_reason / "reason.txt").write_text("bad signature\n")
    without = rejected / ".invalid_20261203T101501Z_v2.tmp"
    without.mkdir()
    (without / "v2.bundle").write_bytes(b"x")
    messages = ingest.recover(demo)
    assert len(messages) == 2 and all("completed interrupted rejection" in m for m in messages)
    names = sorted(p.name for p in rejected.iterdir())
    assert names == ["invalid_20261203T101500Z_v1", "invalid_20261203T101501Z_v2"]
    assert (rejected / names[1] / "reason.txt").read_text() == "interrupted during rejection\n"


def test_sr9_recovery_failures_are_warnings(demo: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    make_task(demo, "other")
    demo.waiting_tmp("demo", "v1").mkdir()
    demo.waiting_tmp("other", "v1").mkdir()
    real = ingest._recover_waiting_tmp

    def flaky(project: Project, task: str, match: re.Match[str], tmp: Path) -> str:
        if task == "demo":
            raise OSError(5, "Input/output error")
        return real(project, task, match, tmp)

    monkeypatch.setattr(ingest, "_recover_waiting_tmp", flaky)
    messages = ingest.recover(demo)
    assert messages[0].startswith("warning: demo: cannot recover v1.tmp")
    assert messages[1] == "other v1: undid interrupted ingest"

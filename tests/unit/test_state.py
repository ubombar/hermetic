"""state.py: status.yml (DESIGN 10.2, NFR-4) and the state directories (README 4.6)."""

import re
from pathlib import Path

import pytest

from hermetic import state
from hermetic.errors import HermeticError
from hermetic.fsutil import delete_tree
from hermetic.paths import Project
from hermetic.state import Status, read_status, write_status

COMMIT = "3f1c" + "0" * 36


def _status(task: str = "demo", version: str = "v1", **kw: str | None) -> Status:
    return Status(task, version, COMMIT, "2026-12-03T10:15:00Z", **kw)  # type: ignore[arg-type]


def _make(project: Project, task: str, st: str, version: str) -> Path:
    paths = project.submission(task, st, version)
    paths.root.mkdir(parents=True)
    write_status(paths.status, _status(task, version))
    return paths.root


@pytest.fixture
def demo(project: Project) -> Project:
    for st in ("waiting", "accepted", "rejected"):
        project.state_root("demo", st).mkdir(parents=True)
    return project


def test_nfr_4_status_file_format(tmp_path: Path) -> None:
    path = tmp_path / "status.yml"
    status = _status(run_status="succeeded", started="2026-12-03T10:20:11Z")
    write_status(path, status)
    text = path.read_text()
    keys = re.findall(r"^(\w+):", text, flags=re.M)
    assert keys == [
        "task", "version", "commit", "submitted", "run_status", "started", "reason", "decided"
    ]  # fmt: skip
    assert "reason: null" in text
    assert read_status(path) == status


def test_status_accepts_unquoted_yaml_timestamps(tmp_path: Path) -> None:
    path = tmp_path / "status.yml"
    path.write_text(
        f"task: demo\nversion: v3\ncommit: {COMMIT}\nsubmitted: 2026-12-03T10:15:00Z\n"
        "run_status: not_run\n"
    )
    status = read_status(path)
    assert status.submitted == "2026-12-03T10:15:00Z"
    assert status.run_status == "not_run" and status.decided is None


@pytest.mark.parametrize(
    "change",
    [
        {"task": "Bad"},
        {"version": "v01"},
        {"commit": "abc"},
        {"run_status": "done"},
        {"submitted": "yesterday"},
        {"reason": 5},
        {"extra": 1},
        {"commit": None},
    ],
)
def test_sr3_invalid_status_rejected(tmp_path: Path, change: dict[str, object]) -> None:
    data: dict[str, object] = {
        "task": "demo", "version": "v1", "commit": COMMIT, "submitted": "2026-12-03T10:15:00Z"
    }  # fmt: skip
    data.update(change)
    with pytest.raises(HermeticError):
        state.parse_status(data, tmp_path / "status.yml")
    with pytest.raises(HermeticError):
        state.parse_status(["not", "a", "mapping"], tmp_path / "status.yml")


def test_with_changes() -> None:
    s = _status().with_changes(run_status="failed", reason="run failed: exit code 1")
    assert s.run_status == "failed" and s.reason == "run failed: exit code 1"


def test_time_formats() -> None:
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", state.utc_now())
    assert re.fullmatch(r"\d{8}T\d{6}Z", state.utc_stamp())


def test_find_in_each_state(demo: Project) -> None:
    assert state.find(demo, "demo", "v1") is None
    _make(demo, "demo", "rejected", "v1")
    _make(demo, "demo", "accepted", "v2")
    _make(demo, "demo", "waiting", "v3")
    assert state.find(demo, "demo", "v1").state == "rejected"  # type: ignore[union-attr]
    assert state.find(demo, "demo", "v2").state == "accepted"  # type: ignore[union-attr]
    found = state.find(demo, "demo", "v3")
    assert found is not None and found.state == "waiting"
    assert found.status().version == "v3"


def test_find_detects_duplicate_states(demo: Project) -> None:
    _make(demo, "demo", "waiting", "v1")
    _make(demo, "demo", "rejected", "v1")
    with pytest.raises(HermeticError, match="more than one state"):
        state.find(demo, "demo", "v1")


def test_sr3_find_validates_names(demo: Project) -> None:
    with pytest.raises(HermeticError):
        state.find(demo, "../demo", "v1")
    with pytest.raises(HermeticError):
        state.find(demo, "demo", "v01")


def test_get_errors(demo: Project) -> None:
    with pytest.raises(HermeticError, match="no task"):
        state.get(demo, "other", "v1")
    with pytest.raises(HermeticError, match="no submission"):
        state.get(demo, "demo", "v1")
    _make(demo, "demo", "accepted", "v1")
    with pytest.raises(HermeticError, match="is accepted, not waiting"):
        state.get(demo, "demo", "v1", state="waiting")
    assert state.get(demo, "demo", "v1", state="accepted").version == "v1"


def test_move_by_rename(demo: Project) -> None:
    root = _make(demo, "demo", "waiting", "v1")
    (root / "bundle").write_bytes(b"x")
    sub = state.get(demo, "demo", "v1")
    moved = state.move(demo, sub, "rejected")
    assert moved.state == "rejected"
    assert not root.exists()
    assert (moved.paths.root / "bundle").read_bytes() == b"x"
    assert state.find(demo, "demo", "v1") == moved


def test_fr_rev_7_final_states_never_change(demo: Project) -> None:
    _make(demo, "demo", "accepted", "v1")
    _make(demo, "demo", "rejected", "v2")
    for version in ("v1", "v2"):
        sub = state.get(demo, "demo", version)
        for target in ("waiting", "accepted", "rejected"):
            with pytest.raises(HermeticError, match="never change state"):
                state.move(demo, sub, target)


def test_move_refuses_bad_target_and_existing_destination(demo: Project) -> None:
    _make(demo, "demo", "waiting", "v1")
    sub = state.get(demo, "demo", "v1")
    with pytest.raises(HermeticError):
        state.move(demo, sub, "waiting")
    demo.submission("demo", "accepted", "v1").root.mkdir()
    with pytest.raises(HermeticError, match="already exists"):
        state.move(demo, sub, "accepted")
    assert sub.paths.root.is_dir()


def test_listing(demo: Project, tmp_path: Path) -> None:
    _make(demo, "demo", "waiting", "v10")
    _make(demo, "demo", "waiting", "v2")
    _make(demo, "demo", "rejected", "v1")
    _make(demo, "demo", "accepted", "v3")
    # Entries that are not submissions are skipped.
    demo.waiting_tmp("demo", "v11").mkdir()
    demo.invalid_dir("demo", "20261203T101500Z", "v4").mkdir()
    (demo.state_root("demo", "waiting") / "v5").write_text("not a dir")
    (tmp_path / "elsewhere").mkdir()
    (demo.state_root("demo", "waiting") / "v6").symlink_to(tmp_path / "elsewhere")
    _make(demo, "zeta", "waiting", "v1")
    (demo.tasks_dir / "Not_A_Task").mkdir()
    assert state.list_tasks(demo) == ["demo", "zeta"]
    assert [s.version for s in state.list_task(demo, "demo")] == ["v1", "v2", "v3", "v10"]
    assert [s.version for s in state.list_task(demo, "demo", ("waiting",))] == ["v2", "v10"]
    assert [(s.task, s.version) for s in state.list_all(demo, ("waiting",))] == [
        ("demo", "v2"), ("demo", "v10"), ("zeta", "v1")
    ]  # fmt: skip


def test_listing_empty_project(project: Project) -> None:
    assert state.list_tasks(project) == []
    assert state.list_all(project) == []


def test_find_ignores_symlinked_submission_dirs(demo: Project, tmp_path: Path) -> None:
    (tmp_path / "elsewhere").mkdir()
    demo.submission("demo", "waiting", "v1").root.symlink_to(tmp_path / "elsewhere")
    assert state.find(demo, "demo", "v1") is None


def test_move_of_vanished_submission_raises(demo: Project) -> None:
    root = _make(demo, "demo", "waiting", "v1")
    sub = state.get(demo, "demo", "v1")
    delete_tree(root)
    with pytest.raises(HermeticError, match="no longer exists"):
        state.move(demo, sub, "rejected")

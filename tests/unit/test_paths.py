"""paths.py: project location (FR-INIT-4) and the layout of README 6.5 (NFR-3)."""

from pathlib import Path

import pytest

from hermetic.errors import HermeticError
from hermetic.paths import Project


def test_fr_init_4_find_requires_config_and_state_dir(tmp_path: Path) -> None:
    with pytest.raises(HermeticError) as e:
        Project.find(tmp_path)
    assert ".hermetic.yml" in e.value.message
    assert e.value.hint and "hermetic init" in e.value.hint
    (tmp_path / ".hermetic.yml").write_text("image: x\n")
    with pytest.raises(HermeticError, match=r"\.hermetic/"):
        Project.find(tmp_path)
    (tmp_path / ".hermetic").mkdir()
    assert Project.find(tmp_path).root == tmp_path


def test_fr_init_4_find_does_not_search_parents(project: Project) -> None:
    sub = project.root / "sub"
    sub.mkdir()
    with pytest.raises(HermeticError):
        Project.find(sub)


def test_fr_init_4_find_uses_cwd(project: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(project.root)
    assert Project.find().root == project.root.absolute()


def test_fr_init_4_state_dir_must_be_directory(tmp_path: Path) -> None:
    (tmp_path / ".hermetic.yml").write_text("image: x\n")
    (tmp_path / ".hermetic").write_text("")
    with pytest.raises(HermeticError):
        Project.find(tmp_path)


def test_nfr_3_all_paths_inside_project(tmp_path: Path) -> None:
    p = Project(tmp_path)
    state = tmp_path / ".hermetic"
    assert p.config_file == tmp_path / ".hermetic.yml"
    assert p.secrets_file == tmp_path / ".hermetic.secrets.env"
    assert p.lock_file == state / "lock"
    assert p.mirror == state / "mirror.git"
    assert p.history_tasks == state / "history" / "tasks"
    assert p.workspace("t") == state / "tasks/t/workspace"
    assert p.claude_md("t") == state / "tasks/t/claude/CLAUDE.md"
    assert p.drop_dir("t") == state / "tasks/t/submissions"
    assert p.drop_entry("t", "v1.bundle") == state / "tasks/t/submissions/v1.bundle"
    sub = p.submission("t", "waiting", "v3")
    assert sub.root == state / "tasks/t/runs/waiting/v3"
    assert sub.status == sub.root / "status.yml"
    assert sub.bundle == sub.root / "bundle"
    assert sub.run_log == sub.root / "logs" / "run.log"
    assert sub.record == sub.root / "record.yml"
    assert p.waiting_tmp("t", "v3") == state / "tasks/t/runs/waiting/v3.tmp"
    assert (
        p.invalid_dir("t", "20261203T101500Z", "v9")
        == state / "tasks/t/runs/rejected/invalid_20261203T101500Z_v9"
    )
    assert p.history_submission("t", "v2") == state / "history/tasks/t/submissions/v2"
    assert p.history_artifacts("t", "v2") == state / "history/tasks/t/artifacts/v2"
    assert p.history_submission_tmp("t", "v2") == state / "history/tasks/t/submissions/.tmp_v2"
    assert p.history_artifacts_tmp("t", "v2") == state / "history/tasks/t/artifacts/.tmp_v2"
    assert p.history_path("docs/a.md") == state / "history/docs/a.md"
    assert p.history_path("tasks/t/") == state / "history/tasks/t"


@pytest.mark.parametrize(
    "call",
    [
        lambda p: p.task_dir("../evil"),
        lambda p: p.task_dir("Bad"),
        lambda p: p.submission("t", "waiting", "v01"),
        lambda p: p.submission("t", "waiting", "../v1"),
        lambda p: p.submission("t", "nowhere", "v1"),
        lambda p: p.drop_entry("t", "../x"),
        lambda p: p.history_path("../secrets"),
        lambda p: p.history_path("/etc/passwd"),
        lambda p: p.history_submission("t", "v0"),
        lambda p: p.invalid_dir("t", "a/b", "v1"),
    ],
)
def test_sr3_paths_validate_every_name(tmp_path: Path, call) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(HermeticError):
        call(Project(tmp_path))


def test_fr_init_4_symlinked_config_rejected(project: Project, tmp_path: Path) -> None:
    real = tmp_path / "real.yml"
    real.write_text("image: x\n")
    project.config_file.unlink()
    project.config_file.symlink_to(real)
    with pytest.raises(HermeticError, match="symlink"):
        Project.find(project.root)

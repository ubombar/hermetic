import threading
import time

import pytest

from hermetic.errors import HermeticError
from hermetic.project import Project, find_project


def test_paths_under_hermetic(tmp_path):
    p = Project(tmp_path)
    assert p.task_dir("demo") == tmp_path / ".hermetic/tasks/demo"
    assert p.workspace("demo") == tmp_path / ".hermetic/tasks/demo/workspace"
    assert p.settings_file("demo") == p.workspace("demo") / ".claude" / "settings.json"
    assert p.workspace_task_link("demo", "other") == p.workspace("demo") / ".tasks/other"
    with pytest.raises(HermeticError):
        p.task_dir("../x")


def test_find_project_searches_parents_fr_init_3(project):
    sub = project.root / "a" / "b"
    sub.mkdir(parents=True)
    assert find_project(sub, {}).root == project.root


def test_find_project_fails_clearly_fr_init_3(tmp_path):
    with pytest.raises(HermeticError) as exc:
        find_project(tmp_path, {})
    assert "hermetic init" in exc.value.hint


def test_find_project_needs_both_markers_fr_init_3(tmp_path):
    (tmp_path / ".hermetic.yml").write_text("")
    with pytest.raises(HermeticError):
        find_project(tmp_path, {})


def test_agent_root_from_hermetic_root_not_cwd_fr_ag_1(project, tmp_path):
    other = tmp_path / "elsewhere"
    other.mkdir()
    env = {"HERMETIC_TASK": "demo", "HERMETIC_ROOT": str(project.root)}
    assert find_project(other, env).root == project.root


def test_agent_ignores_project_in_cwd_fr_ag_1(project, tmp_path):
    # A project in the working directory must not be used when HERMETIC_ROOT points elsewhere.
    decoy = tmp_path / "decoy"
    (decoy / ".hermetic").mkdir(parents=True)
    (decoy / ".hermetic.yml").write_text("")
    env = {"HERMETIC_TASK": "demo", "HERMETIC_ROOT": str(project.root)}
    assert find_project(decoy, env).root == project.root


def test_agent_without_root_is_error_fr_ag_1(project):
    with pytest.raises(HermeticError, match="HERMETIC_ROOT"):
        find_project(project.root, {"HERMETIC_TASK": "demo"})
    with pytest.raises(HermeticError, match="not a Hermetic project"):
        find_project(project.root, {"HERMETIC_TASK": "demo", "HERMETIC_ROOT": "/nonexistent"})


def test_task_names_sorted_and_only_tasks(project):
    for name in ("zeta", "alpha"):
        project.task_dir(name).mkdir()
        project.meta_file(name).write_text("task: x\ncreated: y\n")
    (project.tasks_dir / "notatask").mkdir()
    assert project.task_names() == ["alpha", "zeta"]


def test_lock_is_exclusive_sr_4(project):
    events = []

    def other():
        with project.lock():
            events.append("other")

    with project.lock():
        thread = threading.Thread(target=other)
        thread.start()
        time.sleep(0.2)
        events.append("main")
    thread.join()
    assert events == ["main", "other"]
    assert project.lock_file.exists()

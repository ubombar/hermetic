import os

from conftest import fake_task

from hermetic.config import Config
from hermetic.links import refresh


def _links(project, task):
    return sorted(os.listdir(project.workspace_tasks_dir(task)))


def test_refresh_links_exactly_shared_tasks_fr_link_1(project):
    fake_task(project, "shared_one", "accepted", shared=True)
    fake_task(project, "unshared", "accepted", shared=False)
    fake_task(project, "rejected_one", "rejected")
    fake_task(project, "ready_one", "ready")
    fake_task(project, "mine")
    refresh(project, Config())
    assert _links(project, "mine") == ["shared_one"]
    assert _links(project, "ready_one") == ["shared_one"]
    link = project.workspace_task_link("mine", "shared_one")
    assert link.is_symlink()
    assert os.path.realpath(link) == os.path.realpath(project.task_dir("shared_one"))
    docs = project.workspace_docs_link("mine")
    assert docs.is_symlink()
    assert os.path.realpath(docs) == os.path.realpath(project.docs_dir)
    assert project.settings_file("mine").exists()


def test_refresh_skips_frozen_tasks_fr_link_1(project):
    fake_task(project, "shared_one", "accepted", shared=True)
    fake_task(project, "done", "failed")
    refresh(project, Config())
    assert not project.workspace_tasks_dir("done").exists()
    assert not project.settings_file("done").exists()
    assert not project.workspace_tasks_dir("shared_one").exists()


def test_refresh_removes_stale_and_foreign_entries_fr_link_1(project):
    fake_task(project, "mine")
    tasks_dir = project.workspace_tasks_dir("mine")
    tasks_dir.mkdir()
    (tasks_dir / "gone").symlink_to("/tmp")
    (tasks_dir / "fake").mkdir()
    (tasks_dir / "fake" / "x").write_text("x")
    docs = project.workspace_docs_link("mine")
    docs.mkdir()
    refresh(project, Config())
    assert _links(project, "mine") == []
    assert docs.is_symlink()


def test_refresh_replaces_tasks_symlink(project, tmp_path):
    fake_task(project, "mine")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "keep").write_text("k")
    project.workspace_tasks_dir("mine").symlink_to(elsewhere)
    refresh(project, Config())
    assert not project.workspace_tasks_dir("mine").is_symlink()
    assert (elsewhere / "keep").exists()

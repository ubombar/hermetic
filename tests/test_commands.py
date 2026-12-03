"""Command functions: init, new, start, decisions, sharing, agent restrictions."""

import os
import subprocess

import pytest
from conftest import agent_ctx, fake_task, make_ctx

from hermetic import commands
from hermetic.errors import HermeticError
from hermetic.meta import read_meta

# init -------------------------------------------------------------------------------


def test_init_creates_layout_fr_init_1(project):
    assert project.config_file.is_file()
    assert project.docs_dir.is_dir() and project.tasks_dir.is_dir()
    assert "coordinator" in project.coordinator_file.read_text()
    assert project.root_claude_md.read_text() == "@.hermetic/COORDINATOR.md\n"


def test_init_never_overwrites_fr_init_1(root):
    (root / ".hermetic.yml").write_text("model: mine\n")
    (root / "CLAUDE.md").write_text("# Mine")
    result = commands.init(make_ctx(root))
    assert (root / ".hermetic.yml").read_text() == "model: mine\n"
    assert (root / "CLAUDE.md").read_text() == "# Mine\n@.hermetic/COORDINATOR.md\n"
    assert ".hermetic.yml" not in result.created
    again = commands.init(make_ctx(root))
    assert again.created == []
    assert (root / "CLAUDE.md").read_text().count("@.hermetic/COORDINATOR.md") == 1


# new --------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["Bad", "1x", "a-b", "x" * 49])
def test_new_rejects_bad_names_fr_new_1(ctx, name):
    with pytest.raises(HermeticError):
        commands.new(ctx, name)


def test_new_creates_workspace_fr_new_2_to_4(ctx, project):
    ws = commands.new(ctx, "demo", brief="Measure the thing.")
    files = {
        ".gitignore",
        ".python-version",
        "CLAUDE.md",
        "main.py",
        "manifest.yml",
        "pyproject.toml",
        "uv.lock",
    }
    assert files <= set(os.listdir(ws))
    assert 'name = "demo"' in (ws / "pyproject.toml").read_text()
    assert (ws / ".python-version").read_text().strip() == "3.13"
    gitignore = (ws / ".gitignore").read_text().split()
    assert {"out/", ".venv/", ".tasks", ".docs"} <= set(gitignore)
    claude = (ws / "CLAUDE.md").read_text()
    assert claude.index("Measure the thing.") < claude.index("Rules (written by Hermetic)")
    assert "hermetic run" in claude and "hermetic fail" in claude
    # git: one commit containing everything; identity is repository-local.
    log = subprocess.run(
        ["git", "log", "--format=%an <%ae>|%s"], cwd=ws, text=True, capture_output=True, check=True
    ).stdout.strip()
    assert log == "hermetic agent (demo) <demo@hermetic.local>|Initial workspace"
    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=ws, text=True, capture_output=True, check=True
    ).stdout
    assert status == ""
    meta = read_meta(project.meta_file("demo"))
    assert meta.status == "working" and meta.created.endswith("Z")
    assert project.settings_file("demo").is_file()
    assert project.workspace_docs_link("demo").is_symlink()


def test_new_placeholder_brief_fr_new_3(ctx):
    ws = commands.new(ctx, "demo")
    assert commands.BRIEF_PLACEHOLDER in (ws / "CLAUDE.md").read_text()


def test_new_rejects_existing_fr_new_1(ctx):
    commands.new(ctx, "demo")
    with pytest.raises(HermeticError, match="already exists"):
        commands.new(ctx, "demo")


def test_new_cleans_up_on_failure(ctx, project):
    def failing(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 1, "", "boom")

    with pytest.raises(HermeticError, match="boom"):
        commands.new(ctx, "demo", runner=failing)
    assert not project.task_dir("demo").exists()


def test_new_refreshes_other_tasks_fr_new_5(ctx, project):
    fake_task(project, "first")
    commands.new(ctx, "second")
    rules = project.settings_file("first").read_text()
    assert "/tasks/second/**" in rules


# start ------------------------------------------------------------------------------


def test_start_builds_argv_and_env_fr_start_1(ctx, project):
    fake_task(project, "demo")
    calls = []
    plan = commands.start(ctx, "demo", exec_fn=calls.append, isatty=lambda: True)
    assert calls == [plan]
    assert plan.argv == [
        "claude",
        "--settings",
        str(project.settings_file("demo")),
        "--remote-control",
        "demo",
        "--model",
        "claude-opus-5-5",
    ]
    assert plan.env["HERMETIC_TASK"] == "demo"
    assert plan.env["HERMETIC_ROOT"] == str(project.root)
    assert plan.env["PATH"] == os.environ["PATH"]
    assert plan.cwd == project.workspace("demo")
    assert project.settings_file("demo").is_file()


def test_start_sets_db_namespace_fr_start_1(ctx, project):
    """DESIGN 9 (2026-12-03, HERMETIC_DB): the session gets `test__<task>`."""
    fake_task(project, "demo")
    plan = commands.start(ctx, "demo", exec_fn=lambda plan: None, isatty=lambda: True)
    assert plan.env["HERMETIC_DB"] == "test__demo"


def test_start_overrides_inherited_db_fr_start_1(project):
    """DESIGN 9 (2026-12-03, HERMETIC_DB): an inherited value is replaced, never kept."""
    fake_task(project, "demo")
    ctx = make_ctx(project.root, HERMETIC_DB="submission__other")
    plan = commands.start(ctx, "demo", exec_fn=lambda plan: None, isatty=lambda: True)
    assert plan.env["HERMETIC_DB"] == "test__demo"


def test_start_uses_configured_model_fr_start_1(ctx, project):
    project.config_file.write_text("model: claude-other\n")
    fake_task(project, "demo")
    plan = commands.start(ctx, "demo", exec_fn=lambda plan: None, isatty=lambda: True)
    assert plan.argv[-2:] == ["--model", "claude-other"]


@pytest.mark.parametrize("status", ["failed", "accepted", "rejected"])
def test_start_refuses_final_tasks_fr_start_1(ctx, project, status):
    fake_task(project, "demo", status)
    calls = []
    with pytest.raises(HermeticError, match="final"):
        commands.start(ctx, "demo", exec_fn=calls.append)
    assert calls == []


def test_start_refuses_without_terminal_fr_start_1(ctx, project):
    fake_task(project, "demo")
    calls = []
    with pytest.raises(HermeticError, match="interactive terminal") as exc:
        commands.start(ctx, "demo", exec_fn=calls.append, isatty=lambda: False)
    assert "hermetic start demo" in exc.value.hint
    assert calls == []


def test_start_requires_task(ctx):
    with pytest.raises(HermeticError, match="task name is required"):
        commands.start(ctx, None, exec_fn=lambda plan: None)


# fail / accept / reject -------------------------------------------------------------


def _all_read_only(path):
    for dirpath, dirnames, filenames in os.walk(path):
        for name in [*dirnames, *filenames]:
            full = os.path.join(dirpath, name)
            if not os.path.islink(full) and os.lstat(full).st_mode & 0o222:
                return False
    return not os.lstat(path).st_mode & 0o222


def test_fail_records_reason_and_freezes_fr_fail_1_fr_freeze_1(ctx, project):
    fake_task(project, "demo")
    meta = commands.fail(ctx, "demo", "no data")
    assert meta.status == "failed" and meta.reason == "no data" and meta.decided
    assert read_meta(project.meta_file("demo")).status == "failed"
    assert _all_read_only(project.task_dir("demo"))


def test_fail_needs_reason(ctx, project):
    fake_task(project, "demo")
    with pytest.raises(HermeticError, match="reason"):
        commands.fail(ctx, "demo", "  ")


def test_accept_needs_ready_fr_acc_1(ctx, project):
    fake_task(project, "demo")
    with pytest.raises(HermeticError, match="status is working"):
        commands.accept(ctx, "demo")


def test_accept_freezes_shares_and_links_fr_acc_1(ctx, project):
    fake_task(project, "demo", "ready")
    fake_task(project, "other")
    meta = commands.accept(ctx, "demo")
    assert meta.status == "accepted" and meta.shared is True and meta.decided
    assert _all_read_only(project.task_dir("demo"))
    assert project.workspace_task_link("other", "demo").is_symlink()


def test_reject_fr_rej_1(ctx, project):
    fake_task(project, "demo", "ready")
    meta = commands.reject(ctx, "demo", "wrong")
    assert meta.status == "rejected" and meta.reason == "wrong"
    assert _all_read_only(project.task_dir("demo"))


# share / unshare --------------------------------------------------------------------


def test_share_unshare_toggle_links_and_meta_fr_share_1(ctx, project):
    fake_task(project, "demo", "ready")
    fake_task(project, "other")
    commands.accept(ctx, "demo")
    link = project.workspace_task_link("other", "demo")
    commands.set_shared(ctx, "demo", False)
    assert not os.path.lexists(link)
    assert read_meta(project.meta_file("demo")).shared is False
    assert _all_read_only(project.task_dir("demo"))
    commands.set_shared(ctx, "demo", True)
    assert link.is_symlink()
    assert read_meta(project.meta_file("demo")).shared is True
    assert _all_read_only(project.task_dir("demo"))


@pytest.mark.parametrize("status", ["working", "ready", "failed", "rejected"])
def test_share_only_accepted_fr_share_1(ctx, project, status):
    fake_task(project, "demo", status)
    for shared in (True, False):
        with pytest.raises(HermeticError):
            commands.set_shared(ctx, "demo", shared)


# Agent restrictions -----------------------------------------------------------------


def test_agent_refused_commands_fr_ag_2(project):
    fake_task(project, "mine")
    fake_task(project, "other", "ready")
    actx = agent_ctx(project, "mine")
    attempts = [
        lambda: commands.accept(actx, "other"),
        lambda: commands.accept(actx, "mine"),
        lambda: commands.reject(actx, "other", "x"),
        lambda: commands.set_shared(actx, "other", True),
        lambda: commands.set_shared(actx, "other", False),
        lambda: commands.new(actx, "third"),
        lambda: commands.init(actx),
    ]
    for attempt in attempts:
        with pytest.raises(HermeticError, match="cannot be run from a task session"):
            attempt()
    assert read_meta(project.meta_file("other")).status == "ready"
    assert not project.task_dir("third").exists()


def test_agent_other_task_refused_fr_ag_1(project):
    fake_task(project, "mine")
    fake_task(project, "other")
    actx = agent_ctx(project, "mine")
    for attempt in (
        lambda: commands.run_task(actx, "other", lambda s: None),
        lambda: commands.fail(actx, "other", "x"),
        lambda: commands.status(actx, "other"),
        lambda: commands.start(actx, "other", exec_fn=lambda p: None),
    ):
        with pytest.raises(HermeticError, match="may not act on 'other'"):
            attempt()
    assert read_meta(project.meta_file("other")).status == "working"


def test_agent_task_from_env_and_root_from_hermetic_root_fr_ag_1(project, tmp_path):
    fake_task(project, "mine")
    fake_task(project, "other")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    actx = agent_ctx(project, "mine", cwd=elsewhere)
    found, metas = commands.status(actx, None)
    assert found.root == project.root
    assert [m.task for m in metas] == ["mine"]
    # cwd inside another task's workspace does not change the task.
    actx = agent_ctx(project, "mine", cwd=project.workspace("other"))
    meta = commands.fail(actx, None, "stuck")
    assert meta.task == "mine"
    assert read_meta(project.meta_file("other")).status == "working"


def test_agent_naming_own_task_is_fine_fr_ag_1(project):
    fake_task(project, "mine")
    _, metas = commands.status(agent_ctx(project, "mine"), "mine")
    assert metas[0].task == "mine"


def test_coordinator_must_name_task_fr_ag_1(ctx, project):
    fake_task(project, "demo")
    for attempt in (
        lambda: commands.run_task(ctx, None, lambda s: None),
        lambda: commands.fail(ctx, None, "x"),
    ):
        with pytest.raises(HermeticError, match="task name is required"):
            attempt()


def test_unknown_task(ctx):
    with pytest.raises(HermeticError, match="no task named"):
        commands.fail(ctx, "nope", "x")


# Lock and interrupted runs -----------------------------------------------------------


def test_lock_wait_is_announced_with_holder_sr_4(project):
    """A command waiting for the lock says which command holds it."""
    import threading
    import time

    fake_task(project, "demo")
    messages = []
    ctx = commands.Context(project.root, make_ctx(project.root).env, notify=messages.append)
    done = []

    def other():
        commands.fail(ctx, "demo", "x")
        done.append(True)

    with project.lock(holder="hermetic run demo"):
        assert "hermetic run demo (pid" in project.lock_file.read_text()
        thread = threading.Thread(target=other)
        thread.start()
        time.sleep(0.3)
        assert not done
    thread.join()
    assert done
    assert len(messages) == 1
    assert messages[0].startswith("waiting for another hermetic command (hermetic run demo (pid")


def test_no_wait_message_when_lock_free(ctx, project):
    fake_task(project, "demo")
    messages = []
    quiet = commands.Context(ctx.cwd, ctx.env, notify=messages.append)
    commands.fail(quiet, "demo", "x")
    assert messages == []


def _in_progress(project, name):
    from hermetic.meta import write_meta

    meta = read_meta(project.meta_file(name))
    meta.run = {"in_progress": True, "started": "2026-12-03T00:00:00Z", "started_by": "agent"}
    write_meta(project.meta_file(name), meta)


def test_status_shows_stale_in_progress_run_as_interrupted(ctx, project):
    fake_task(project, "demo")
    _in_progress(project, "demo")
    _, metas = commands.status(ctx, None)
    assert metas[0].run["in_progress"] is False
    assert metas[0].run["failure"].startswith("interrupted")
    assert read_meta(project.meta_file("demo")).run["in_progress"] is True  # not rewritten


def test_status_keeps_live_run_in_progress(ctx, project):
    fake_task(project, "demo")
    _in_progress(project, "demo")
    with project.lock(holder="hermetic run demo"):
        _, metas = commands.status(ctx, "demo")
    assert metas[0].run["in_progress"] is True

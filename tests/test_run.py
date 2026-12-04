"""Run tests (FR-RUN-*). Tasks are created with the real `hermetic new` (uv, git)."""

import os
import stat

import pytest
from conftest import agent_ctx, fake_task, make_ctx, run, write_workspace

from hermetic import commands
from hermetic.config import Config
from hermetic.errors import HermeticError
from hermetic.links import refresh
from hermetic.manifest import Output
from hermetic.meta import read_meta
from hermetic.run import _base_env, check_outputs, read_git_commit, snapshot_exclude

MANIFEST = "description: d\nmethodology: m\n"


@pytest.fixture
def task(ctx):
    commands.new(ctx, "mine")
    return "mine"


def shared_source(project, name="src", content="real\n"):
    """An accepted, shared task with artifacts/data.txt."""
    fake_task(project, name, "accepted", shared=True)
    artifacts = project.artifacts_dir(name)
    artifacts.mkdir()
    (artifacts / "data.txt").write_text(content)
    return name


# Units ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("rel", "excluded"),
    [
        (".git", True),
        (".venv", True),
        ("out", True),
        (".tasks", True),
        (".docs", True),
        (".claude", True),
        ("CLAUDE.md", True),
        ("__pycache__", True),
        ("pkg/__pycache__", True),
        ("main.py", False),
        ("pkg/out", False),
        ("docs/CLAUDE.md", False),
        (".gitignore", False),
    ],
)
def test_snapshot_exclusions_fr_run_4(rel, excluded):
    assert snapshot_exclude(rel) is excluded


def test_base_env_drops_task_and_db():
    """DESIGN 9 (2026-12-03, HERMETIC_DB): no inherited value reaches the run."""
    env = _base_env(
        {
            "HERMETIC_TASK": "mine",
            "HERMETIC_DB": "test__mine",
            "VIRTUAL_ENV": "/v",
            "UV_PROJECT_ENVIRONMENT": "/v",
            "PATH": "/bin",
        }
    )
    assert env == {"PATH": "/bin"}


def test_read_git_commit_without_git_sr_3(tmp_path):
    git = tmp_path / ".git"
    (git / "refs" / "heads").mkdir(parents=True)
    (git / "HEAD").write_text("ref: refs/heads/main\n")
    assert read_git_commit(tmp_path) is None
    (git / "packed-refs").write_text("# pack-refs\n" + "a" * 40 + " refs/heads/main\n")
    assert read_git_commit(tmp_path) == "a" * 40
    (git / "refs" / "heads" / "main").write_text("b" * 40 + "\n")
    assert read_git_commit(tmp_path) == "b" * 40
    (git / "HEAD").write_text("c" * 40 + "\n")
    assert read_git_commit(tmp_path) == "c" * 40
    assert read_git_commit(tmp_path / "nothing") is None


def _git(tmp_path):
    git = tmp_path / ".git"
    (git / "refs" / "heads").mkdir(parents=True)
    return git


@pytest.mark.parametrize(
    "head",
    ["ref: ../../secret", "ref: refs/../../secret", "ref: /etc/hosts", "ref: HEAD", "zzzz"],
)
def test_read_git_commit_rejects_bad_refs_sr_3(tmp_path, head):
    git = _git(tmp_path)
    (tmp_path / "secret").write_text("a" * 40)
    (git / "HEAD").write_text(head + "\n")
    assert read_git_commit(tmp_path) is None


def test_read_git_commit_requires_hex_hash_sr_3(tmp_path):
    git = _git(tmp_path)
    (git / "HEAD").write_text("ref: refs/heads/main\n")
    (git / "refs" / "heads" / "main").write_text("not a hash\n")
    assert read_git_commit(tmp_path) is None
    (git / "refs" / "heads" / "main").write_text("f" * 64 + "\n")
    assert read_git_commit(tmp_path) == "f" * 64


def test_read_git_commit_does_not_block_on_fifo_sr_3(tmp_path):
    git = _git(tmp_path)
    os.mkfifo(git / "HEAD")
    assert read_git_commit(tmp_path) is None  # returns instead of hanging
    os.unlink(git / "HEAD")
    (git / "HEAD").write_text("ref: refs/heads/main\n")
    os.mkfifo(git / "refs" / "heads" / "main")
    assert read_git_commit(tmp_path) is None


def test_read_git_commit_ignores_links_devices_and_big_files_sr_3(tmp_path):
    git = _git(tmp_path)
    (git / "HEAD").symlink_to("/dev/zero")
    assert read_git_commit(tmp_path) is None
    os.unlink(git / "HEAD")
    (git / "HEAD").write_text("ref: refs/heads/main\n")
    (git / "refs" / "heads" / "main").symlink_to("/dev/zero")
    assert read_git_commit(tmp_path) is None
    os.unlink(git / "refs" / "heads" / "main")
    (git / "packed-refs").write_text("x" * (2 << 20))
    assert read_git_commit(tmp_path) is None


def test_read_git_commit_git_link_ignored_sr_3(tmp_path):
    real = tmp_path / "real"
    (real / ".git").mkdir(parents=True)
    (real / ".git" / "HEAD").write_text("a" * 40)
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / ".git").symlink_to(real / ".git")
    assert read_git_commit(ws) is None


def test_check_outputs_fr_run_7(tmp_path):
    (tmp_path / "f.txt").write_text("x")
    (tmp_path / "d" / "sub").mkdir(parents=True)
    (tmp_path / "d" / "sub" / "g").write_text("g")
    assert check_outputs(tmp_path, [Output("f.txt", False), Output("d", True)]) is None
    assert "missing" in check_outputs(tmp_path, [Output("nope", False)])
    assert "not a regular file" in check_outputs(tmp_path, [Output("d", False)])
    assert "not a directory" in check_outputs(tmp_path, [Output("f.txt", True)])
    (tmp_path / "ln").symlink_to(tmp_path / "f.txt")
    assert "not a regular file" in check_outputs(tmp_path, [Output("ln", False)])
    (tmp_path / "d" / "ln").symlink_to(tmp_path / "f.txt")
    assert "not a regular file or directory" in check_outputs(tmp_path, [Output("d", True)])


# Runs -------------------------------------------------------------------------------


def test_template_run_succeeds_fr_run_6_fr_run_8(project, ctx, task):
    outcome, log = run(ctx, task)
    assert outcome.success, log
    meta = read_meta(project.meta_file(task))
    assert meta.status == "ready"
    assert (project.artifacts_dir(task) / "hello.txt").is_file()
    assert "hermetic run mine started" in project.run_log(task).read_text()
    r = meta.run
    assert r["exit_code"] == 0 and r["success"] is True and r["started_by"] == "coordinator"
    assert set(r["code"]) == {
        ".gitignore",
        ".python-version",
        "main.py",
        "manifest.yml",
        "pyproject.toml",
        "uv.lock",
    }
    assert r["git_commit"] and len(r["git_commit"]) == 40
    assert r["outputs"][0]["path"] == "hello.txt" and r["outputs"][0]["size"] > 0
    assert r["environment"]["python"].startswith("Python 3.")
    assert r["environment"]["uv"].startswith("uv ")


def test_run_dir_is_deleted_fr_run_10(ctx, project, task):
    write_workspace(
        project,
        task,
        "import os, pathlib\n"
        "out = pathlib.Path(os.environ['HERMETIC_OUT_DIR'])\n"
        "(out / 'cwd.txt').write_text(os.getcwd())\n",
        MANIFEST + "outputs: [cwd.txt]\n",
    )
    outcome, log = run(ctx, task)
    assert outcome.success, log
    run_cwd = (project.artifacts_dir(task) / "cwd.txt").read_text()
    assert "hermetic-run-" in run_cwd
    assert not os.path.exists(run_cwd)


def test_missing_required_file_refused_fr_run_2(ctx, project, task):
    (project.workspace(task) / "uv.lock").unlink()
    with pytest.raises(HermeticError, match="uv.lock"):
        run(ctx, task)
    assert read_meta(project.meta_file(task)).run is None


def test_invalid_manifest_refused_fr_run_2(ctx, project, task):
    (project.workspace(task) / "manifest.yml").write_text("description: x\n")
    with pytest.raises(HermeticError, match="manifest"):
        run(ctx, task)


def test_snapshot_excludes_and_keeps_symlinks_fr_run_4_sr_2(ctx, project, task, tmp_path):
    ws = project.workspace(task)
    (ws / "data").mkdir()
    (ws / "data" / "big.bin").write_text("data")
    (ws / "data_link").symlink_to("data")
    (ws / "out").mkdir()
    (ws / "out" / "old.txt").write_text("x")
    (ws / ".claude").mkdir(exist_ok=True)
    (ws / "__pycache__").mkdir()
    (ws / "lib").mkdir()
    (ws / "lib" / "helper.py").write_text("X = 1\n")
    outcome, log = run(ctx, task)
    assert outcome.success, log
    code = project.code_dir(task)
    names = set(os.listdir(code))
    assert {
        ".git",
        ".venv",
        "out",
        ".tasks",
        ".docs",
        ".claude",
        "CLAUDE.md",
        "__pycache__",
    }.isdisjoint(names)
    assert (code / "data_link").is_symlink()
    assert os.readlink(code / "data_link") == "data"
    code_hashes = read_meta(project.meta_file(task)).run["code"]
    assert "lib/helper.py" in code_hashes and "data/big.bin" in code_hashes
    assert code_hashes["data_link"] == "link -> data"
    assert not any(k.startswith("data_link/") for k in code_hashes)


@pytest.mark.parametrize(
    "make_link",
    [
        lambda ws, outside: (ws / "helper.py").symlink_to(outside / "helper.py"),
        lambda ws, outside: (ws / "data").symlink_to(os.path.relpath(outside, ws)),
        lambda ws, outside: (ws / "inner").symlink_to("/" + str(ws).lstrip("/")),
        lambda ws, outside: (ws / "via_tasks").symlink_to(".docs"),
    ],
    ids=["absolute-file", "relative-outside", "absolute-inside", "through-docs"],
)
def test_outside_or_absolute_workspace_links_refused(ctx, project, task, tmp_path, make_link):
    """Code reached through workspace links would run unrecorded, so the run is refused."""
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "helper.py").write_text("X = 1\n")
    make_link(project.workspace(task), outside)
    before = read_meta(project.meta_file(task))
    with pytest.raises(HermeticError, match="workspace link") as exc:
        run(ctx, task)
    assert "input" in exc.value.hint
    assert read_meta(project.meta_file(task)) == before
    assert not project.code_dir(task).exists()


def test_links_inside_excluded_folders_are_ignored(ctx, project, task):
    ws = project.workspace(task)
    (ws / "out").mkdir()
    (ws / "out" / "x").symlink_to("/etc/hosts")
    outcome, log = run(ctx, task)
    assert outcome.success, log


def test_outputs_copied_without_following_links_fr_run_7_sr_2(ctx, project, task):
    write_workspace(
        project,
        task,
        "import os, pathlib\n"
        "out = pathlib.Path(os.environ['HERMETIC_OUT_DIR'])\n"
        "(out / 'figs' / 'sub').mkdir(parents=True)\n"
        "(out / 'figs' / 'sub' / 'a.txt').write_text('a')\n"
        "os.symlink('/etc/hosts', out / 'figs' / 'evil')\n",
        MANIFEST + "outputs: [figs/]\n",
    )
    outcome, log = run(ctx, task)
    assert not outcome.success
    assert "not a regular file or directory" in outcome.failure
    assert os.listdir(project.artifacts_dir(task)) == []


def test_directory_output_collected_fr_run_8(ctx, project, task):
    write_workspace(
        project,
        task,
        "import os, pathlib\n"
        "out = pathlib.Path(os.environ['HERMETIC_OUT_DIR'])\n"
        "(out / 'figs' / 'sub').mkdir(parents=True)\n"
        "(out / 'figs' / 'sub' / 'a.txt').write_text('a')\n"
        "(out / 'extra.txt').write_text('undeclared')\n",
        MANIFEST + "outputs: [figs/]\n",
    )
    outcome, log = run(ctx, task)
    assert outcome.success, log
    assert outcome.artifacts == ["figs/sub/a.txt"]
    assert not (project.artifacts_dir(task) / "extra.txt").exists()


def test_failed_run_empties_artifacts_and_returns_to_working_fr_run_8(ctx, project, task):
    outcome, _ = run(ctx, task)
    assert outcome.success
    (project.workspace(task) / "main.py").write_text("raise SystemExit(3)\n")
    outcome, _ = run(ctx, task)
    assert not outcome.success and outcome.failure == "main.py exited with code 3"
    meta = read_meta(project.meta_file(task))
    assert meta.status == "working"
    assert meta.run["exit_code"] == 3 and meta.run["outputs"] == []
    assert os.listdir(project.artifacts_dir(task)) == []
    assert "main.py exited with code 3" in project.run_log(task).read_text()


def test_inputs_resolved_from_hermetic_not_workspace_fr_run_3(ctx, project, task):
    """A fake file in the workspace's own .tasks/ must not be used."""
    source = shared_source(project, content="real\n")
    refresh(project, Config())
    ws_link = project.workspace_task_link(task, source)
    ws_link.unlink()
    (ws_link / "artifacts").mkdir(parents=True)
    (ws_link / "artifacts" / "data.txt").write_text("FAKE\n")
    write_workspace(
        project,
        task,
        "import os, pathlib\n"
        "out = pathlib.Path(os.environ['HERMETIC_OUT_DIR'])\n"
        "text = pathlib.Path('.tasks/src/artifacts/data.txt').read_text()\n"
        "(out / 'copy.txt').write_text(text)\n",
        MANIFEST + "inputs: [.tasks/src/artifacts/data.txt]\noutputs: [copy.txt]\n",
    )
    outcome, log = run(ctx, task)
    assert outcome.success, log
    assert (project.artifacts_dir(task) / "copy.txt").read_text() == "real\n"


def test_input_from_unknown_task_refused_even_if_in_workspace_fr_run_3(ctx, project, task):
    fake = project.workspace_tasks_dir(task) / "ghost" / "artifacts"
    fake.mkdir(parents=True)
    (fake / "x.txt").write_text("x")
    write_workspace(
        project, task, "pass\n", MANIFEST + "inputs: [.tasks/ghost/artifacts/x.txt]\noutputs: [a]\n"
    )
    with pytest.raises(HermeticError, match="no task named 'ghost'"):
        run(ctx, task)


@pytest.mark.parametrize(("status", "shared"), [("accepted", False), ("ready", None)])
def test_input_from_unshared_task_refused_fr_run_3(ctx, project, task, status, shared):
    fake_task(project, "other", status, shared=shared)
    project.artifacts_dir("other").mkdir()
    (project.artifacts_dir("other") / "x").write_text("x")
    write_workspace(
        project, task, "pass\n", MANIFEST + "inputs: [.tasks/other/artifacts/x]\noutputs: [a]\n"
    )
    with pytest.raises(HermeticError, match="not accepted and shared"):
        run(ctx, task)


def test_missing_input_refused_fr_run_3(ctx, project, task):
    write_workspace(project, task, "pass\n", MANIFEST + "inputs: [.docs/none.md]\noutputs: [a]\n")
    with pytest.raises(HermeticError, match="does not exist"):
        run(ctx, task)


def test_input_escaping_through_link_refused_fr_run_3(ctx, project, task, tmp_path):
    (tmp_path / "secret.txt").write_text("s")
    (project.docs_dir / "escape").symlink_to(tmp_path / "secret.txt")
    write_workspace(project, task, "pass\n", MANIFEST + "inputs: [.docs/escape]\noutputs: [a]\n")
    with pytest.raises(HermeticError, match="leads outside"):
        run(ctx, task)


def test_only_declared_inputs_present_fr_run_5(ctx, project, task):
    (project.docs_dir / "declared.md").write_text("d")
    (project.docs_dir / "undeclared.md").write_text("u")
    write_workspace(
        project,
        task,
        "import os, pathlib\n"
        "out = pathlib.Path(os.environ['HERMETIC_OUT_DIR'])\n"
        "res = [str(os.path.exists(p)) for p in\n"
        "       ('.docs/declared.md', '.docs/undeclared.md', '.git', 'CLAUDE.md')]\n"
        "(out / 'r.txt').write_text(','.join(res))\n",
        MANIFEST + "inputs: [.docs/declared.md]\noutputs: [r.txt]\n",
    )
    outcome, log = run(ctx, task)
    assert outcome.success, log
    assert (project.artifacts_dir(task) / "r.txt").read_text() == "True,False,False,False"
    hashes = read_meta(project.meta_file(task)).run["inputs"][".docs/declared.md"]
    assert hashes == [{"path": ".docs/declared.md", "sha256": hashes[0]["sha256"]}]


def test_directory_input_hashes_each_file_fr_run_9(ctx, project, task):
    (project.docs_dir / "notes" / "sub").mkdir(parents=True)
    (project.docs_dir / "notes" / "a.md").write_text("a")
    (project.docs_dir / "notes" / "sub" / "b.md").write_text("b")
    write_workspace(
        project,
        task,
        "import os, pathlib\n"
        "out = pathlib.Path(os.environ['HERMETIC_OUT_DIR'])\n"
        "text = pathlib.Path('.docs/notes/sub/b.md').read_text()\n"
        "(out / 'b.txt').write_text(text)\n",
        MANIFEST + "inputs: [.docs/notes/]\noutputs: [b.txt]\n",
    )
    outcome, log = run(ctx, task)
    assert outcome.success, log
    files = read_meta(project.meta_file(task)).run["inputs"][".docs/notes"]
    assert [f["path"] for f in files] == [".docs/notes/a.md", ".docs/notes/sub/b.md"]


def test_agent_run_records_agent_and_hides_task_env_fr_run_9(project, task):
    write_workspace(
        project,
        task,
        "import os, pathlib\n"
        "out = pathlib.Path(os.environ['HERMETIC_OUT_DIR'])\n"
        "(out / 'env.txt').write_text(os.environ.get('HERMETIC_TASK', 'unset'))\n",
        MANIFEST + "outputs: [env.txt]\n",
    )
    outcome, log = run(agent_ctx(project, task), None)
    assert outcome.success, log
    assert (project.artifacts_dir(task) / "env.txt").read_text() == "unset"
    assert read_meta(project.meta_file(task)).run["started_by"] == "agent"


def test_run_sets_db_namespace_fr_run_6(ctx, project, task):
    """DESIGN 9 (2026-12-03, HERMETIC_DB): main.py sees `submission__<task>`."""
    write_workspace(
        project,
        task,
        "import os, pathlib\n"
        "out = pathlib.Path(os.environ['HERMETIC_OUT_DIR'])\n"
        "(out / 'db.txt').write_text(os.environ.get('HERMETIC_DB', 'unset'))\n",
        MANIFEST + "outputs: [db.txt]\n",
    )
    outcome, log = run(ctx, task)
    assert outcome.success, log
    assert (project.artifacts_dir(task) / "db.txt").read_text() == "submission__mine"


def test_run_ignores_inherited_db_fr_run_6(project, task):
    """DESIGN 9 (2026-12-03, HERMETIC_DB): a task session's `test__<task>` never leaks in."""
    write_workspace(
        project,
        task,
        "import os, pathlib\n"
        "out = pathlib.Path(os.environ['HERMETIC_OUT_DIR'])\n"
        "(out / 'db.txt').write_text(os.environ.get('HERMETIC_DB', 'unset'))\n",
        MANIFEST + "outputs: [db.txt]\n",
    )
    ctx = make_ctx(project.root, HERMETIC_DB=f"test__{task}")
    outcome, log = run(ctx, task)
    assert outcome.success, log
    assert (project.artifacts_dir(task) / "db.txt").read_text() == "submission__mine"


def test_artifacts_mode_is_plain_file(ctx, project, task):
    outcome, _ = run(ctx, task)
    mode = os.lstat(project.artifacts_dir(task) / "hello.txt").st_mode
    assert stat.S_ISREG(mode)


def test_input_hashes_taken_before_main_py_fr_run_9(ctx, project, task):
    """Runs are not confined; the recorded input hash is the one main.py started with."""
    from hermetic.fsutil import sha256_file

    doc = project.docs_dir / "d.md"
    doc.write_text("original")
    original = sha256_file(doc)
    write_workspace(
        project,
        task,
        "import os, pathlib\n"
        "pathlib.Path('.docs/d.md').write_text('changed by main.py')\n"
        "(pathlib.Path(os.environ['HERMETIC_OUT_DIR']) / 'a').write_text('a')\n",
        MANIFEST + "inputs: [.docs/d.md]\noutputs: [a]\n",
    )
    outcome, log = run(ctx, task)
    assert outcome.success, log
    recorded = read_meta(project.meta_file(task)).run["inputs"][".docs/d.md"][0]["sha256"]
    assert recorded == original


def test_failed_run_after_ready_clears_old_result(ctx, project, task):
    outcome, _ = run(ctx, task)
    assert outcome.success
    (project.workspace(task) / "main.py").write_text("raise SystemExit(1)\n")
    run(ctx, task)
    meta = read_meta(project.meta_file(task))
    assert meta.status == "working" and "in_progress" not in meta.run

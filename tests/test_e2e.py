"""End-to-end acceptance scenarios AS-1 to AS-6 with the real CLI, uv and git."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from hermetic.meta import read_meta
from hermetic.project import Project


class Hermetic:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.project = Project(root.resolve())

    def __call__(self, *args: str, ok: bool = True, cwd: Path | None = None, **env: str):
        base = {k: v for k, v in os.environ.items() if not k.startswith("HERMETIC_")}
        done = subprocess.run(
            [sys.executable, "-m", "hermetic.cli", *args],
            cwd=cwd or self.root,
            env={**base, **env},
            text=True,
            capture_output=True,
        )
        if ok:
            assert done.returncode == 0, done.stdout + done.stderr
        else:
            assert done.returncode != 0, done.stdout + done.stderr
        return done

    def meta(self, task: str):
        return read_meta(self.project.meta_file(task))


def read_only(path: Path) -> bool:
    for dirpath, dirnames, filenames in os.walk(path):
        for name in [*dirnames, *filenames]:
            full = os.path.join(dirpath, name)
            if not os.path.islink(full) and os.lstat(full).st_mode & 0o222:
                return False
    return True


@pytest.fixture
def h(tmp_path: Path) -> Hermetic:
    root = tmp_path / "project"
    root.mkdir()
    hermetic = Hermetic(root)
    hermetic("init")
    return hermetic


@pytest.fixture
def accepted_demo(h: Hermetic) -> Hermetic:
    h("new", "demo")
    h("run", "demo")
    h("accept", "demo")
    return h


def test_as_1_init_new_run(h: Hermetic):
    """AS-1: init, new demo, run demo on the template -> ready with artifacts, code, run.log."""
    h("new", "demo")
    done = h("run", "demo")
    assert "succeeded" in done.stdout
    p = h.project
    assert (p.artifacts_dir("demo") / "hello.txt").is_file()
    assert (p.code_dir("demo") / "main.py").is_file()
    assert p.run_log("demo").is_file()
    assert h.meta("demo").status == "ready"


def test_as_2_accept_then_new(accepted_demo: Hermetic):
    """AS-2: accept demo, new second -> demo frozen; second has .tasks/demo and .docs."""
    h = accepted_demo
    h("new", "second")
    p = h.project
    assert h.meta("demo").status == "accepted"
    assert read_only(p.task_dir("demo"))
    link = p.workspace_task_link("second", "demo")
    assert link.is_symlink() and (link / "artifacts" / "hello.txt").is_file()
    assert p.workspace_docs_link("second").is_symlink()


def test_as_3_declared_and_undeclared_inputs(accepted_demo: Hermetic):
    """AS-3: a declared input is readable in the run; an undeclared one does not exist."""
    h = accepted_demo
    h("new", "second")
    p = h.project
    (p.docs_dir / "undeclared.md").write_text("secret")
    ws = p.workspace("second")
    (ws / "manifest.yml").write_text(
        "description: d\nmethodology: m\n"
        "inputs:\n  - .tasks/demo/artifacts/hello.txt\noutputs:\n  - result.txt\n"
    )
    (ws / "main.py").write_text(
        "import os, pathlib\n"
        "out = pathlib.Path(os.environ['HERMETIC_OUT_DIR'])\n"
        "text = pathlib.Path('.tasks/demo/artifacts/hello.txt').read_text()\n"
        "seen = os.path.exists('.docs/undeclared.md')\n"
        "(out / 'result.txt').write_text(f'{len(text)} {seen}')\n"
    )
    assert (ws / ".docs" / "undeclared.md").exists()  # visible in the workspace
    h("run", cwd=ws, HERMETIC_TASK="second", HERMETIC_ROOT=str(p.root))
    demo_hash = h.meta("demo").run["outputs"][0]["sha256"]
    size = h.meta("demo").run["outputs"][0]["size"]
    assert (p.artifacts_dir("second") / "result.txt").read_text() == f"{size} False"
    run = h.meta("second").run
    assert run["started_by"] == "agent"
    assert run["inputs"] == {
        ".tasks/demo/artifacts/hello.txt": [
            {"path": ".tasks/demo/artifacts/hello.txt", "sha256": demo_hash}
        ]
    }


def test_as_4_unshare_share(accepted_demo: Hermetic):
    """AS-4: unshare removes the link from second, share restores it; meta records shared."""
    h = accepted_demo
    h("new", "second")
    link = h.project.workspace_task_link("second", "demo")
    h("unshare", "demo")
    assert not os.path.lexists(link)
    assert h.meta("demo").shared is False
    assert "Edit(" in h.project.settings_file("second").read_text()
    h("share", "demo")
    assert link.is_symlink()
    assert h.meta("demo").shared is True
    assert read_only(h.project.task_dir("demo"))


@pytest.mark.parametrize(
    ("main_py", "cause"),
    [
        ("import sys\nprint('bad things')\nsys.exit(1)\n", "main.py exited with code 1"),
        ("print('forgot the output')\n", "declared output 'hello.txt' is missing"),
    ],
)
def test_as_5_failing_run(h: Hermetic, main_py: str, cause: str):
    """AS-5: exit 1 or a missing output -> working, empty artifacts, cause in run.log."""
    h("new", "demo")
    h("run", "demo")
    (h.project.workspace("demo") / "main.py").write_text(main_py)
    done = h("run", "demo", ok=False)
    assert cause in done.stderr
    assert h.meta("demo").status == "working"
    assert os.listdir(h.project.artifacts_dir("demo")) == []
    log = h.project.run_log("demo").read_text()
    assert cause in log
    if "bad things" in main_py:
        assert "bad things" in log


def test_as_6_fail_and_reject(h: Hermetic):
    """AS-6: fail and reject give final statuses with reasons; frozen; run and start refused."""
    h("new", "one")
    h("new", "two")
    h(
        "fail",
        "--reason",
        "x",
        cwd=h.project.workspace("one"),
        HERMETIC_TASK="one",
        HERMETIC_ROOT=str(h.project.root),
    )
    h("run", "two")
    h("reject", "two", "--reason", "y")
    for task, status, reason in (("one", "failed", "x"), ("two", "rejected", "y")):
        meta = h.meta(task)
        assert (meta.status, meta.reason) == (status, reason)
        assert meta.decided
        assert read_only(h.project.task_dir(task))
        assert "error:" in h("run", task, ok=False).stderr
        assert "final" in h("start", task, ok=False).stderr

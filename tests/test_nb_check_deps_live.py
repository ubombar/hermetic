"""SPEC 3.4 "Before a run, and dependencies", 6.2: `nb check`, `nb dep add` and the notebook
template against real marimo 0.26.1. No ClickHouse.

Slow (sandboxed environments, a headless server), so it runs only with HERMETIC_LIVE_MARIMO=1.
"""

import json
import os
import re
import signal
import subprocess
import time
from pathlib import Path

import pytest

from hermetic import MARIMO, templates
from hermetic.nb import check, deps
from hermetic.nb.lock import Lock

try:  # stream A moves these out of `explore`
    from hermetic.nb.lifecycle import free_port, ws_attach
except ImportError:
    from hermetic.explore import free_port, ws_attach

pytestmark = pytest.mark.skipif(
    os.environ.get("HERMETIC_LIVE_MARIMO") != "1", reason="set HERMETIC_LIVE_MARIMO=1"
)

HEAD = """# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "marimo==0.26.1",
# ]
# ///

import marimo

__generated_with = "0.26.1"
app = marimo.App(width="medium")


@app.cell(hide_code=True)
def _():
    import os
    import pathlib

    import marimo as mo

    OUT = pathlib.Path(os.environ["HERMETIC_OUT"])
    (OUT / "seen.txt").write_text(os.environ["HERMETIC_RUN"] + " " + os.environ["HERMETIC_DB"])
    return (mo,)
"""
TAIL = """

if __name__ == "__main__":
    app.run()
"""
FAILING_CELLS = """

@app.cell(hide_code=True)
def _():
    x = 1 / 0
    return (x,)


@app.cell(hide_code=True)
def _(x):
    y = x + 1
    return
"""


def workspace(repo: Path, source: str) -> Path:
    notebook = repo / ".hermetic" / "workspaces" / "Q0001" / "notebook.py"
    notebook.parent.mkdir(parents=True, exist_ok=True)
    notebook.write_text(source)
    return notebook


def test_check_passing_and_failing(git_repo: Path):
    """SPEC 3.4: `nb check` prints `ok`, or the failing cells with their errors."""
    notebook = workspace(git_repo, HEAD + TAIL)
    ok, text = check.check(git_repo, "Q0001", dict(os.environ))
    assert (ok, text) == (True, "ok")
    assert not (git_repo / ".hermetic" / "runs").exists()

    notebook.write_text(HEAD + FAILING_CELLS + TAIL)
    ok, text = check.check(git_repo, "Q0001", dict(os.environ))
    assert not ok
    assert text.startswith("failed: 1 cell\n── cell 2 · error ── x = 1 / 0\n")
    assert "ZeroDivisionError: division by zero" in text
    assert text.endswith("── not run (a cell they depend on failed) ──\ncell 3")


def test_template_is_a_valid_marimo_notebook(tmp_path: Path):
    """SPEC 6.2: the template, with both cells' code hidden, passes `marimo check`."""
    notebook = tmp_path / "notebook.py"
    notebook.write_text(templates.notebook("Q0001"))
    assert notebook.read_text().count("@app.cell(hide_code=True)\n") == 2
    done = subprocess.run([*MARIMO, "check", "--strict", str(notebook)], capture_output=True,
                          text=True)  # fmt: skip
    assert done.returncode == 0, done.stdout + done.stderr


@pytest.fixture
def kernel_lock(tmp_path: Path):
    """A headless sandboxed server, started by hand like `tests/test_nb_live.py`'s `live`."""
    notebook = tmp_path / "notebook.py"
    notebook.write_text(HEAD.replace('os.environ["HERMETIC_OUT"]', '"."') + TAIL)
    port = free_port()
    log = tmp_path / "marimo.log"
    with log.open("wb") as handle:
        proc = subprocess.Popen(
            [*MARIMO, "edit", "--sandbox", "--headless", "--port", str(port), str(notebook)],
            stdout=handle,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    try:
        url = None
        for _ in range(600):
            match = re.search(r"https?://\S+access_token=[\w-]+", log.read_text(errors="replace"))
            if match:
                url = match.group(0)
                break
            time.sleep(0.5)
        assert url, log.read_text()
        ws_attach(url)
        notebook_id = None
        for _ in range(30):
            listing = subprocess.run(
                [*MARIMO, "pair", "list", "--url", url], capture_output=True, text=True
            )
            found = json.loads(listing.stdout or "{}").get("notebooks", [])
            if found:
                notebook_id = found[0]["notebook_id"]
                break
            time.sleep(1)
        assert notebook_id, listing.stdout
        yield Lock("Q0001", url, notebook_id, os.getpid(), port, str(notebook), str(tmp_path),
                   str(tmp_path / "out"), "2026-12-05T00:00:00Z", "test")  # fmt: skip
    finally:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(30)


def test_dep_add_installs_and_pins(kernel_lock: Lock):
    """SPEC 3.4: `nb dep add` installs in the kernel's sandbox and pins in the header."""
    text = deps.add(kernel_lock, ["six"])
    assert text.startswith("installed: six\npinned in notebook.py:\n")
    assert re.search(r'^    "six==[\d.]+"$', text, re.MULTILINE), text
    pinned = deps.dependencies(Path(kernel_lock.notebook).read_text())
    assert any(re.fullmatch(r"six==[\d.]+", d) for d in pinned), pinned

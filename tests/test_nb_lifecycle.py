"""SPEC 3.4 "The kernel and its lock": `nb start`, `nb stop`, `nb open` without a marimo server.

The real server is covered by `tests/test_nb_live.py` (HERMETIC_LIVE_MARIMO=1).
"""

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from hermetic.errors import HermeticError
from hermetic.nb import kernel, lifecycle, lock
from hermetic.new import new


@pytest.fixture
def workspace(initialised: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(lifecycle.tempfile, "gettempdir", lambda: str(tmp_path / "tmp"))
    new(initialised, [], "q", "c")
    return initialised / ".hermetic/workspaces/Q0001"


def make_lock(workspace: Path, pid: int) -> lock.Lock:
    return lock.Lock(
        question="Q0001", url="http://localhost:1?access_token=tok", notebook_id="nb-1",
        pid=pid, port=1, notebook=str(workspace / "notebook.py"),
        checkout=str(workspace.parents[2]), out="/tmp/out", started_at="2026-12-05T10:00:00Z",
        hermetic_version="test",
    )  # fmt: skip


def sleeper() -> subprocess.Popen:
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    threading.Thread(target=proc.wait, daemon=True).start()  # reap it once it is stopped
    return proc


def test_ws_url_keeps_token_and_host():
    url = lifecycle.ws_url("http://localhost:27181?access_token=abc-DEF_1")
    assert url.startswith("ws://localhost:27181/ws?session_id=s_")
    assert url.endswith("&access_token=abc-DEF_1")


def test_notebook_id_from_pair_list(tmp_path: Path):
    """SPEC 7: `pair list --url` lists the server's notebooks; it can be empty at first."""
    nb = tmp_path / "notebook.py"
    listing = {"notebooks": [{"notebook_id": "other", "path": str(tmp_path / "x.py")},
                             {"notebook_id": "mine", "path": str(nb)}]}  # fmt: skip
    assert lifecycle.notebook_id(json.dumps(listing), nb) == "mine"
    assert lifecycle.notebook_id(json.dumps({"notebooks": []}), nb) is None
    assert lifecycle.notebook_id("", nb) is None


def test_kernel_paths_are_outside_the_repository(workspace: Path, tmp_path: Path):
    """SPEC 3.4: HERMETIC_OUT and the log live in the system temp folder."""
    env = lifecycle.kernel_env({"PATH": "/bin"}, "Q0001")
    assert env["HERMETIC_RUN"] == "explore" and env["HERMETIC_DB"] == "scratch_q0001"
    assert env["HERMETIC_OUT"] == str(tmp_path / "tmp/hermetic/Q0001/nb")
    assert lifecycle.log_path("Q0001") == tmp_path / "tmp/hermetic/Q0001/marimo.log"


def test_cell_count(workspace: Path):
    assert lifecycle.cell_count(workspace / "notebook.py") == 2  # the template's two cells


def test_start_reports_the_background_error(workspace: Path):
    """SPEC 3.4: if the background process dies, `start` says why (here: no uvx on PATH)."""
    checked = []
    env = {k: v for k, v in os.environ.items() if k != "PATH"} | {"PATH": "/nonexistent"}
    with pytest.raises(HermeticError, match="uvx was not found on PATH: install uv"):
        lifecycle.start(workspace, "Q0001", env, prepare=lambda e, db: checked.append(db))
    assert checked == ["scratch_q0001"]
    assert lock.read(workspace) is None and not lock.path(workspace).exists()


def test_start_checks_clickhouse_first(workspace: Path):
    """SPEC 3.4: the query-log check (default `prepare`) runs before anything is started."""
    with pytest.raises(HermeticError, match="HERMETIC_CLICKHOUSE_USER is not set"):
        lifecycle.start(workspace, "Q0001", {})
    assert not lifecycle.log_path("Q0001").exists()


def test_start_returns_the_running_kernel(workspace: Path, monkeypatch: pytest.MonkeyPatch):
    """SPEC 3.4: with a live lock, `start` reports that kernel instead of starting another."""
    proc = sleeper()
    try:
        lock.write(workspace, make_lock(workspace, proc.pid))
        cells = [
            kernel.CellState(0, "a", "", "", "idle", True, [], [], None),
            kernel.CellState(1, "b", "", "", "exception", True, [], ["x: y"], None),
        ]
        monkeypatch.setattr(kernel, "read_cells", lambda lk, ids=None: cells)
        found, summary = lifecycle.start(workspace, "Q0001", {}, prepare=pytest.fail)
        assert found.pid == proc.pid
        assert summary == lifecycle.Summary(cells=2, failed=1, already_running=True)
    finally:
        proc.kill()


def test_stop_and_open(workspace: Path):
    """SPEC 3.4: `stop` sends SIGTERM to the lock's process and reports the saved cells;
    `open` gives the lock's URL; both need a live lock in this checkout."""
    with pytest.raises(HermeticError, match="not running: start it with `hermetic nb start`"):
        lifecycle.open_url(workspace, "Q0001")
    with pytest.raises(HermeticError, match="not running"):
        lifecycle.stop(workspace, "Q0001")
    proc = sleeper()
    lock.write(workspace, make_lock(workspace, proc.pid))
    assert lifecycle.open_url(workspace, "q0001") == "http://localhost:1?access_token=tok"
    assert lifecycle.stop(workspace, "Q0001") == 2
    assert proc.poll() is not None and not lock.path(workspace).exists()


def test_background_error_reads_the_last_error_line(tmp_path: Path):
    log = tmp_path / "marimo.log"
    log.write_text("marimo noise\nhermetic error: first\nmore\nhermetic error: last\n")
    assert lifecycle.background_error(log) == f"last (log: {log})"
    log.write_text("Traceback ...\n")
    assert lifecycle.background_error(log) == f"see {log}"

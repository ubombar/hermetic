"""SPEC 3.4 "The kernel and its lock", DoD 11: `nb start` / `nb stop` with a real marimo server.

Slow (starts a sandboxed server), so it runs only with HERMETIC_LIVE_MARIMO=1. ClickHouse is
not used: `prepare` (the query-log check and `scratch_<id>`) is replaced by a no-op, and the
notebook has no connection cell.
"""

import os
import socket
from pathlib import Path

import pytest
from conftest import commit_all

from hermetic.nb import kernel, lifecycle, lock
from hermetic.new import new

pytestmark = pytest.mark.skipif(
    os.environ.get("HERMETIC_LIVE_MARIMO") != "1", reason="set HERMETIC_LIVE_MARIMO=1"
)

NOTEBOOK = """# /// script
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

    import marimo as mo
    print("started", os.environ["HERMETIC_RUN"], os.environ["HERMETIC_DB"])
    return (mo,)


@app.cell(hide_code=True)
def _(mo):
    mo.md("# Title")
    return


@app.cell(hide_code=True)
def _():
    broken = 1 / 0
    return (broken,)


if __name__ == "__main__":
    app.run()
"""


def no_clickhouse(env, database):
    pass


def port_open(port: int) -> bool:
    with socket.socket() as sock:
        return sock.connect_ex(("127.0.0.1", port)) == 0


def test_start_runs_every_cell_then_stop(initialised: Path):
    new(initialised, [], "live", "c")
    workspace = initialised / ".hermetic/workspaces/Q0001"
    (workspace / "notebook.py").write_text(NOTEBOOK)
    commit_all(initialised, "test notebook")
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMETIC_")}

    found, summary = lifecycle.start(initialised, "Q0001", env, prepare=no_clickhouse)
    try:
        assert summary == lifecycle.Summary(cells=3, failed=1, already_running=False)
        assert lock.read(workspace) == found and found.question == "Q0001"
        assert found.pid != os.getpid() and found.checkout == str(initialised)
        assert (lock.path(workspace).stat().st_mode & 0o777) == 0o600
        cells = kernel.read_cells(found)
        assert [c.status for c in cells] == ["idle", "idle", "exception"]  # all ran once
        assert ("stdout", "started explore scratch_q0001\n") in cells[0].console
        assert lifecycle.open_url(initialised, "Q0001") == found.url

        again, summary = lifecycle.start(initialised, "Q0001", env, prepare=pytest.fail)
        assert again == found and summary.already_running and summary.cells == 3
    finally:
        saved = lifecycle.stop(initialised, "Q0001")
    assert saved == 3
    assert not lock.path(workspace).exists() and not lock.alive(found.pid)
    assert not port_open(found.port)  # marimo's process group is gone

"""SPEC 3.10: the `nb` foundation against a real headless marimo 0.26.1 server.

Slow (starts a sandboxed server), so it runs only with HERMETIC_LIVE_MARIMO=1. It is the
contract the `nb` commands are built on: create and run in one call, read in the next,
timeouts interrupt the cell.
"""

import json
import os
import re
import signal
import subprocess
import time
from pathlib import Path

import pytest

from hermetic import MARIMO
from hermetic.nb import kernel, result
from hermetic.nb.lifecycle import free_port, ws_attach
from hermetic.nb.lock import Lock

pytestmark = pytest.mark.skipif(
    os.environ.get("HERMETIC_LIVE_MARIMO") != "1", reason="set HERMETIC_LIVE_MARIMO=1"
)

NOTEBOOK = """# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "marimo==0.26.1",
#     "pandas",
# ]
# ///

import marimo

__generated_with = "0.26.1"
app = marimo.App(width="medium")


@app.cell(hide_code=True)
def _():
    import marimo as mo
    import pandas as pd
    return mo, pd


if __name__ == "__main__":
    app.run()
"""


@pytest.fixture(scope="module")
def live(tmp_path_factory: pytest.TempPathFactory):
    folder = tmp_path_factory.mktemp("live")
    notebook = folder / "notebook.py"
    notebook.write_text(NOTEBOOK)
    port = free_port()
    log = folder / "marimo.log"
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
        for _ in range(30):  # the notebook registers shortly after the attach
            listing = subprocess.run(
                [*MARIMO, "pair", "list", "--url", url], capture_output=True, text=True
            )
            found = json.loads(listing.stdout or "{}").get("notebooks", [])
            if found:
                notebook_id = found[0]["notebook_id"]
                break
            time.sleep(1)
        assert notebook_id, listing.stdout
        yield (
            Lock(
                question="Q0001",
                url=url,
                notebook_id=notebook_id,
                pid=os.getpid(),
                port=port,
                notebook=str(notebook),
                checkout=str(folder),
                out=str(folder / "out"),
                started_at="2026-12-05T00:00:00Z",
                hermetic_version="test",
            ),
            notebook,
        )
    finally:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(30)


def test_create_run_then_read(live, tmp_path: Path):
    lk, notebook = live
    created = kernel.execute(
        lk,
        "import marimo._code_mode as cm\n"
        "async with cm.get_context() as ctx:\n"
        "    cid = ctx.create_cell("
        + kernel.literal('print("hi")\ndf = pd.DataFrame({"a": range(30)})\ndf')
        + ", hide_code=True)\n"
        "    ctx.run_cell(cid)\n"
        f"print({kernel.MARKER!r} + __import__('json').dumps(cid))\n",
    )
    assert created.succeeded and "hi" in created.stdout
    cid = created.payload
    [cell] = kernel.read_cells(lk, [cid])
    assert cell.status == "idle" and cell.hide_code and cell.defs == ["df"]
    text = result.block(cell, tmp_path)
    assert text.startswith(f"cell {cid} · ok\n── output ──\n")
    assert "… (30 rows in total" in text and "── stdout ──\nhi" in text
    assert "def _(pd):\n    print" in notebook.read_text()  # saved by marimo
    assert "@app.cell(hide_code=True)\ndef _(pd):" in notebook.read_text()


def test_failure_and_timeout_interrupt(live):
    lk, _ = live
    failed = kernel.execute(
        lk,
        "import marimo._code_mode as cm\n"
        "async with cm.get_context() as ctx:\n"
        "    cid = ctx.create_cell('boom = 1 / 0')\n"
        "    ctx.run_cell(cid)\n",
    )
    assert not failed.succeeded and "ZeroDivisionError" in failed.stderr
    cells = kernel.read_cells(lk)
    boom = next(c for c in cells if c.defs == ["boom"])
    assert result.status(boom) == "error" and "ZeroDivisionError" in " ".join(boom.errors)

    slow = kernel.execute(
        lk,
        "import marimo._code_mode as cm\n"
        "async with cm.get_context() as ctx:\n"
        "    cid = ctx.create_cell('import time\\nfor _i in range(120):\\n    time.sleep(1)\\n"
        "slept = True')\n"
        "    ctx.run_cell(cid)\n",
        timeout=15,
    )
    assert slow.timed_out and not slow.succeeded
    sleeper = next(c for c in kernel.read_cells(lk) if c.defs == ["slept", "time"])
    assert sleeper.status == "interrupted"

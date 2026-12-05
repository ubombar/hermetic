"""SPEC 3.4 ("Cells", "The result block"): every cell command against a real marimo 0.26.1.

Slow (starts a sandboxed server), so it runs only with HERMETIC_LIVE_MARIMO=1. The kernel is
started like the `live` fixture in `tests/test_nb_live.py`. `client` is a sqlite3 connection
(DBAPI 2.0, which `mo.sql` accepts), so `--sql` cells really run without ClickHouse.
The tests share one kernel and build on each other, in file order.
"""

import json
import os
import re
import signal
import subprocess
import time

import pytest

from hermetic import MARIMO
from hermetic.errors import HermeticError
from hermetic.nb import cells, kernel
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
    import sqlite3

    import marimo as mo
    import pandas as pd

    client = sqlite3.connect(":memory:")
    return client, mo, pd


@app.cell(hide_code=True)
def _(mo):
    mo.md("# Q0001")
    return


if __name__ == "__main__":
    app.run()
"""


@pytest.fixture(scope="module")
def live(tmp_path_factory: pytest.TempPathFactory):
    folder = tmp_path_factory.mktemp("cells")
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
        lk = Lock(
            question="Q0001", url=url, notebook_id=notebook_id, pid=os.getpid(), port=port,
            notebook=str(notebook), checkout=str(folder), out=str(folder / "out"),
            started_at="2026-12-05T00:00:00Z", hermetic_version="test",
        )  # fmt: skip
        for cell in kernel.read_cells(lk):  # what `nb start` does: run every cell once
            cells.rerun(lk, cell.id)
        yield lk, notebook
    finally:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(30)


def ids(lk: Lock) -> list[str]:
    return [c.id for c in kernel.read_cells(lk)]


def new_id(text: str) -> str:
    return text.split()[1]


def test_list_fixed_cells(live):
    """SPEC 3.4 (`nb list`): position, ID, status, kind, first line, names defined."""
    lk, _ = live
    text, code = cells.list_cells(lk)
    rows = text.splitlines()
    assert code == 0 and rows[0].split() == [
        "#",
        "id",
        "status",
        "kind",
        "first",
        "line",
        "defines",
    ]
    assert rows[1].split()[2:5] == ["ok", "python", "import"] and "client, mo, pd" in rows[1]
    assert rows[2].split()[2:4] == ["ok", "markdown"]


def test_append_python_sql_md(live):
    """SPEC 3.4: append runs the cell and prints its block; cells are saved hidden; --sql runs
    through `client`, --md renders."""
    lk, notebook = live
    text, code = cells.append(lk, 'print("hi")\nnums = pd.DataFrame({"n": range(30)})\nnums')
    cid = new_id(text)
    assert code == 0 and text.startswith(f"cell {cid} · ok\n── output ──\n")
    assert "(30 rows in total, 10 shown)" in text and "── stdout ──\nhi" in text
    assert "@app.cell(hide_code=True)\ndef _(pd):\n    print(" in notebook.read_text()

    text, code = cells.append(lk, "SELECT 1 AS one, 2 AS two\n", kind="sql", as_="small")
    assert code == 0 and "one" in text and "two" in text, text
    assert 'small = mo.sql(f"""\nSELECT 1 AS one, 2 AS two\n""", engine=client)' in (
        notebook.read_text().replace("\n    ", "\n")  # marimo indents the cell body
    )
    text, code = cells.append(lk, "## Findings\n\nAll *good*.", kind="md")
    assert code == 0 and "Findings" in text and "All good." in text
    listing = cells.list_cells(lk)[0].splitlines()
    assert listing[-2].split()[3:6] == ["sql", "SELECT", "1"] and listing[-2].endswith("small")
    assert listing[-1].split()[3:5] == ["markdown", "##"]


def test_insert_replace_also_ran_and_rules(live):
    """SPEC 3.4: insert at a position; replace reruns dependents (`also ran`); positions 1-2."""
    lk, _ = live
    base, _ = cells.insert(lk, "base = 1", after=ids(lk)[1])
    base_id = new_id(base)
    assert ids(lk)[2] == base_id
    dep, _ = cells.insert(lk, "doubled = base * 2\nprint(doubled)", before=ids(lk)[3])
    dep_id = new_id(dep)
    assert ids(lk)[3] == dep_id and "── stdout ──\n2" in dep

    text, code = cells.replace(lk, base_id, "base = 5")
    assert code == 0 and text.endswith(f"── also ran ──\n{dep_id} ok")
    assert "10" in cells.show(lk, dep_id)[0]

    text, code = cells.replace(lk, base_id, "base = 1 / 0")
    assert code == 1 and text.startswith(f"cell {base_id} · error") and "ZeroDivisionError" in text

    first, title = ids(lk)[:2]
    for call, message in [
        (lambda: cells.replace(lk, first, "x = 1"), "cannot be replaced"),
        (lambda: cells.rm(lk, title), "cannot be removed"),
        (lambda: cells.move(lk, title, after=base_id), "cannot be moved"),
        (lambda: cells.insert(lk, "x = 1", before=title), "nothing can go before position 3"),
        (lambda: cells.move(lk, base_id, before=title), "nothing can go before position 3"),
        (lambda: cells.rerun(lk, "Nope"), "no cell Nope in the notebook"),
    ]:
        with pytest.raises(HermeticError, match=message):
            call()
    assert ids(lk)[:2] == [first, title]


def test_show_move_rerun_rm(live):
    """SPEC 3.4: show without running; move only reorders; rerun; rm."""
    lk, _ = live
    text, _ = cells.append(lk, "import random\nroll = random.random()\nroll")
    cid = new_id(text)
    shown, code = cells.show(lk, cid)
    assert code == 0 and shown.startswith("── code ──\nimport random\n")
    assert shown.endswith(text.split("\n", 1)[1])  # same output: it did not run again
    again, _ = cells.rerun(lk, cid)
    assert again.startswith(f"cell {cid} · ok") and again != text

    assert cells.move(lk, cid, after=ids(lk)[1]) == (f"cell {cid} moved to position 3", 0)
    assert ids(lk)[2] == cid
    assert cells.rm(lk, cid)[0].startswith(f"cell {cid} removed")
    assert cid not in ids(lk)


def test_eval_in_scratchpad(live):
    """SPEC 3.4 (`nb eval`): sees the notebook's variables, prints the last value and stdout,
    saves nothing."""
    lk, notebook = live
    before = notebook.read_text()
    text, code = cells.eval_(lk, "print(len(nums))\nint(nums.n.sum())")
    assert code == 0 and text == "── value ──\n435\n── stdout ──\n30"
    text, code = cells.eval_(lk, "nums.head(3)")
    assert code == 0 and "(5 rows" not in text and text.startswith("── value ──\n")
    text, code = cells.eval_(lk, "1 / 0")
    assert code == 1 and "ZeroDivisionError" in text
    assert notebook.read_text() == before


def test_timeout_interrupts(live):
    """SPEC 3.4: `--timeout`: the cell is interrupted and the block says so (exit 1)."""
    lk, _ = live
    text, code = cells.append(
        lk, "import time\nfor _i in range(120):\n    time.sleep(1)\nslept = True", timeout=15
    )
    assert code == 1
    assert re.match(r"cell \w+ · interrupted\n", text), text
    assert text.endswith("timed out after 15 s: the cell was interrupted")

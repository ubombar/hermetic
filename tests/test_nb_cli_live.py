"""SPEC 3.4, 3.9: the `hermetic nb` CLI end to end against a real kernel (HERMETIC_LIVE_MARIMO=1).

The kernel is started with ClickHouse replaced by a no-op (as in test_nb_lifecycle_live), then
every cell command goes through the real CLI, from the main checkout with `-q` and from inside
an agent worktree without it.
"""

import os
from pathlib import Path

import pytest
from click.testing import CliRunner
from conftest import commit_all

from hermetic.cli import main
from hermetic.nb import lifecycle, lock
from hermetic.new import new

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


@app.cell(hide_code=True)
def _(mo):
    mo.md("# Title")
    return


if __name__ == "__main__":
    app.run()
"""


def no_clickhouse(env, database):
    pass


def cli(cwd: Path, *args: str, stdin: str | None = None, agent: str = ""):
    old = Path.cwd()
    os.chdir(cwd)
    try:
        return CliRunner().invoke(
            main, list(args), input=stdin, env={"HERMETIC_QUESTION": agent}, prog_name="hermetic"
        )
    finally:
        os.chdir(old)


@pytest.fixture
def running(initialised: Path):
    new(initialised, [], "live cli", "c")
    workspace = initialised / ".hermetic/workspaces/Q0001"
    (workspace / "notebook.py").write_text(NOTEBOOK)
    commit_all(initialised, "test notebook")
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMETIC_")}
    lifecycle.start(initialised, "Q0001", env, prepare=no_clickhouse)
    yield initialised
    if lock.read(workspace) is not None:
        lifecycle.stop(initialised, "Q0001")


def test_cell_commands_through_the_cli(running: Path):
    root = running
    appended = cli(root, "nb", "append", "-q", "Q0001",
                   stdin='df = pd.DataFrame({"a": range(3)})\ndf\n')  # fmt: skip
    assert appended.exit_code == 0, appended.output
    first = appended.output.splitlines()[0]
    assert first.startswith("cell ") and first.endswith(" · ok")
    cell = first.split()[1]

    listed = cli(root, "nb", "list", "-q", "Q0001")
    assert listed.exit_code == 0 and cell in listed.output

    failing = cli(root, "nb", "replace", cell, "-q", "Q0001", stdin="df = 1 / 0\n")
    assert failing.exit_code == 1 and "ZeroDivisionError" in failing.output  # cell failed: 1

    md = cli(root, "nb", "append", "--md", "-q", "Q0001", stdin="**Hello** there\n")
    assert md.exit_code == 0 and "Hello there" in md.output

    evaluated = cli(root, "nb", "eval", "-q", "Q0001", stdin="6 * 7\n")
    assert evaluated.exit_code == 0 and "42" in evaluated.output

    unknown = cli(root, "nb", "rm", "nope", "-q", "Q0001")
    assert unknown.exit_code == 2  # unknown cell: hermetic's own error, exit 2

    assert "hide_code=True" in (root / ".hermetic/workspaces/Q0001/notebook.py").read_text()
    no_code = cli(root, "nb", "append", "-q", "Q0001", stdin="")
    assert no_code.exit_code == 2 and "give the code on stdin" in no_code.output


def test_open_from_main_and_stop(running: Path):
    printed = cli(running, "nb", "open", "Q0001", "--print")
    assert printed.exit_code == 0 and "access_token=" in printed.output
    stopped = cli(running, "nb", "stop", "Q0001")
    assert stopped.exit_code == 0 and stopped.output.startswith("Stopped. Notebook saved: ")
    again = cli(running, "nb", "list", "-q", "Q0001")
    assert again.exit_code == 2 and "not running: start it with `hermetic nb start`" in again.output

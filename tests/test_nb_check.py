"""SPEC 3.4 "Before a run, and dependencies": `nb check` without a marimo server.

marimo's export is replaced by a fake that writes an HTML file shaped like marimo 0.26.1's
(the `notebook` and `session` JSON it embeds; see `hermetic.nb.check`).
"""

import json
import subprocess
from pathlib import Path

import pytest

from hermetic import MARIMO
from hermetic.errors import HermeticError
from hermetic.nb import check

TRACEBACK = (
    '<span class="codehilite"><div class="highlight"><pre><span></span>'
    '<span class="gt">Traceback (most recent call last):</span>\n'
    '  File <span class="nb">"/tmp/__marimo__cell_MJUe_.py"</span>, line 1, in &lt;module&gt;\n'
    "    x = 1 / 0\n"
    '<span class="gr">ZeroDivisionError</span>: <span class="n">division by zero</span>\n'
    "</pre></div>\n</span>"
)


def html(cells: list[tuple[str, str, list[dict]]]) -> str:
    """An export the way marimo 0.26.1 embeds it: notebook (order, code) and session."""
    notebook = {"cells": [{"id": i, "code": code, "name": "_"} for i, code, _ in cells]}
    session = {"cells": [{"id": i, "outputs": outputs, "console": []} for i, _, outputs in cells]}
    return (
        "<html><script>window.__MARIMO_MOUNT_CONFIG__ = {\n"
        f'"notebook": {json.dumps(notebook)},\n'
        f'"session": {json.dumps(session)},\n'
        '"runtimeConfig": null};</script></html>'
    )


OK = [{"type": "data", "data": {"text/plain": ""}}]
FAILING = html(
    [
        ("Hbol", "import marimo as mo", OK),
        ("MJUe", "\nx = 1 / 0", [{"type": "error", "ename": "ZeroDivisionError",
                                  "evalue": "division by zero", "traceback": [TRACEBACK]}]),
        ("vblA", "y = x + 1", [{"type": "error", "ename": "Ancestor raised",
                                "evalue": "An ancestor raised an exception", "traceback": []}]),
        ("bkHC", "a = 2", [{"type": "error", "ename": "multiple-defs",
                            "evalue": "The variable 'a' was defined by another cell",
                            "traceback": []}]),
    ]
)  # fmt: skip


def test_failures_name_positions_errors_and_cells_not_run():
    """SPEC 3.4: `nb check` prints the failing cells with their errors."""
    text = check.describe(FAILING, "MarimoExceptionRaisedError: division by zero\n", 1)
    assert text.splitlines()[0] == "failed: 2 cells"
    assert "── cell 2 · error ── x = 1 / 0\nTraceback (most recent call last):" in text
    assert "ZeroDivisionError: division by zero" in text and "<span" not in text
    assert "── cell 4 · error ── a = 2\nmultiple-defs: The variable 'a'" in text
    assert text.endswith("── not run (a cell they depend on failed) ──\ncell 3")


def test_unreadable_html_falls_back_to_the_tail_of_marimos_output():
    """SPEC 3.4: at worst, the tail of marimo's output."""
    output = "\n".join(f"line {i}" for i in range(100)) + "\n"
    text = check.describe("", output, 2)
    assert text.startswith("failed: marimo exited with code 2\n── marimo output ──\n")
    assert text.endswith("line 99") and "line 69" not in text and "line 70" in text
    assert check.describe("", "", 2) == "failed: marimo exited with code 2"


@pytest.fixture
def notebook(git_repo: Path) -> Path:
    path = git_repo / ".hermetic" / "workspaces" / "Q0007" / "notebook.py"
    path.parent.mkdir(parents=True)
    path.write_text("# notebook\n")
    return path


def fake_export(monkeypatch: pytest.MonkeyPatch, code: int, page: str | None, seen: dict):
    real = subprocess.run

    def run(argv, **kwargs):
        if argv[: len(MARIMO)] != MARIMO:  # git
            return real(argv, **kwargs)
        seen.update(argv=argv, **kwargs)
        out = Path(kwargs["env"]["HERMETIC_OUT"])
        seen["out_existed"] = out.is_dir()
        if page is not None:
            Path(argv[argv.index("-o") + 1]).write_text(page)
        return subprocess.CompletedProcess(argv, code, stdout="marimo says\n")

    monkeypatch.setattr(check.subprocess, "run", run)


def test_check_runs_the_saved_notebook_like_run(notebook: Path, monkeypatch: pytest.MonkeyPatch):
    """SPEC 3.4: export html --sandbox, HERMETIC_RUN=check, scratch database, temp OUT."""
    seen: dict = {}
    fake_export(monkeypatch, 0, "<html></html>", seen)
    before = set(notebook.parent.parent.parent.rglob("*"))
    ok, text = check.check(notebook.parent, "q0007", {"HERMETIC_CLICKHOUSE_USER": "me"})
    assert (ok, text) == (True, "ok")
    argv = seen["argv"]
    assert argv[: len(MARIMO) + 3] == [*MARIMO, "export", "html", "--sandbox"]
    assert argv[len(MARIMO) + 3] == ".hermetic/workspaces/Q0007/notebook.py"
    assert seen["cwd"] == notebook.parents[3]
    env = seen["env"]
    assert env["HERMETIC_CLICKHOUSE_USER"] == "me" and env["HERMETIC_QUESTION"] == "Q0007"
    assert env["HERMETIC_RUN"] == "check" and env["HERMETIC_DB"] == "scratch_q0007"
    assert seen["out_existed"] and not Path(env["HERMETIC_OUT"]).exists()  # cleaned up
    assert not Path(argv[argv.index("-o") + 1]).exists()
    assert set(notebook.parent.parent.parent.rglob("*")) == before  # nothing recorded


def test_check_failure(notebook: Path, monkeypatch: pytest.MonkeyPatch):
    """SPEC 3.4: a failing notebook reports its failing cells."""
    fake_export(monkeypatch, 1, FAILING, {})
    ok, text = check.check(notebook.parent, "Q0007", {})
    assert not ok and text.startswith("failed: 2 cells\n")

    fake_export(monkeypatch, 1, None, {})  # no HTML at all (e.g. the sandbox failed)
    ok, text = check.check(notebook.parent, "Q0007", {})
    assert not ok and text == "failed: marimo exited with code 1\n── marimo output ──\nmarimo says"


def test_check_without_a_notebook(git_repo: Path):
    with pytest.raises(HermeticError, match="no notebook for Q0001"):
        check.check(git_repo, "Q0001", {})

"""SPEC 3.4 ("Cells", "The result block"): the `nb` cell commands, without a server.

The kernel is replaced by fakes shaped like what marimo 0.26.1 returns; the live tests are in
`tests/test_nb_cells_live.py`.
"""

import ast
import re
from pathlib import Path

import pytest

from hermetic.errors import HermeticError
from hermetic.nb import cells, kernel
from hermetic.nb.kernel import CellState, Execution, Output
from hermetic.nb.lock import Lock

ORDER = ["Hbol", "MJUe", "A", "B", "C"]


def test_wrap_python_sql_md():
    """SPEC 3.4: `--sql` wraps as `NAME = mo.sql(f...)`, `--md` as `mo.md(r...)`."""
    assert cells.wrap("x = 1\n\n") == "x = 1"
    assert cells.wrap("SELECT 1\n", "sql") == '_df = mo.sql(f"""\nSELECT 1\n""", engine=client)'
    assert cells.wrap("SELECT {n}", "sql", "counts").startswith('counts = mo.sql(f"""\n')
    assert cells.wrap("# Hi\n\n\\d", "md") == 'mo.md(r"""\n# Hi\n\n\\d\n""")'


@pytest.mark.parametrize(
    ("code", "kind", "name", "message"),
    [
        ("", "python", "_df", "no code on stdin"),
        ("  \n", "sql", "_df", "no code on stdin"),
        ('SELECT """x"""', "sql", "_df", 'cannot contain """'),
        ('a """ b', "md", "_df", 'cannot contain """'),
        ("SELECT 1", "sql", "1bad", "not a Python name"),
        ("SELECT 1", "sql", "class", "not a Python name"),
        ("x", "rust", "_df", "unknown cell kind"),
    ],
)
def test_wrap_refuses(code, kind, name, message):
    """SPEC 3.4: text with \"\"\" is refused for --sql and --md; --as must be a name."""
    with pytest.raises(HermeticError, match=message):
        cells.wrap(code, kind, name)


def test_kind_and_first_line():
    """SPEC 3.4 (`nb list`): kind detected from the code; SQL/markdown show the text inside."""
    sql = cells.wrap("\nSELECT count()\nFROM t", "sql", "n")
    assert cells.kind(sql) == "sql" and cells.first_line(sql) == "SELECT count()"
    ui_sql = '_df = mo.sql(\n    f"""\n    SELECT 1\n    """\n)'  # as marimo's editor writes it
    assert cells.kind(ui_sql) == "sql" and cells.first_line(ui_sql) == "SELECT 1"
    md = cells.wrap("# Results", "md")
    assert cells.kind(md) == "markdown" and cells.first_line(md) == "# Results"
    assert cells.kind('mo.md(f"# {QUESTION}")') == "markdown"
    assert cells.kind("import os\nx = mo.sql") == "python"
    assert cells.first_line("\n# setup\nimport os") == "# setup"
    assert cells.first_line("x = '" + "a" * 100 + "'").endswith("…")


@pytest.mark.parametrize(
    ("op", "args", "problem"),
    [
        ("replace", {"target": "A"}, None),
        ("replace", {"target": "Hbol"}, "position 1: positions 1 and 2 .* cannot be replaced"),
        ("move", {"target": "MJUe", "after": "C"}, "position 2: .* cannot be moved"),
        ("rm", {"target": "Hbol"}, "cannot be removed"),
        ("rerun", {"target": "Hbol"}, None),
        ("insert", {"after": "MJUe"}, None),  # becomes position 3
        ("insert", {"before": "A"}, None),  # also position 3
        ("insert", {"before": "MJUe"}, "nothing can go before position 3"),
        ("insert", {"after": "Hbol"}, "nothing can go before position 3"),
        ("move", {"target": "C", "before": "A"}, None),
        ("move", {"target": "C", "before": "MJUe"}, "nothing can go before position 3"),
        ("move", {"target": "A", "after": "A"}, "next to itself"),
        ("rm", {"target": "nope"}, "no cell nope in the notebook: see `hermetic nb list`"),
        ("insert", {"after": "nope"}, "no cell nope"),
    ],
)
def test_placement_rules(op, args, problem):
    """SPEC 3.4: positions 1-2 are fixed; nothing is inserted before position 3; unknown IDs."""
    found = cells.placement_problem(ORDER, op, **args)
    if problem is None:
        assert found is None
    else:
        assert found is not None and re.search(problem, found)


@pytest.mark.parametrize("op", ["append", "insert", "replace", "rerun", "move", "rm"])
def test_scripts_compile_and_carry_the_rules(op):
    """SPEC 3.4: one code-mode script per change; created and replaced cells are hidden."""
    text = cells.script(op, target="A", after="B", code='x = """{1}"""\nprint(x)')
    compile(text, "script", "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
    assert "def _placement_problem(" in text and kernel.MARKER in text
    if op in ("append", "insert", "replace"):
        assert "hide_code=True" in text and repr('x = """{1}"""\nprint(x)') in text


def test_anchor_required():
    """SPEC 3.4: insert and move take exactly one of --after / --before."""
    lk = fake_lock("/tmp")
    with pytest.raises(HermeticError, match="exactly one of --after ID or --before ID"):
        cells.insert(lk, "x = 1")
    with pytest.raises(HermeticError, match="exactly one"):
        cells.move(lk, "A", after="B", before="C")


# --- the two-call pattern, with a fake kernel --------------------------------------------------


def fake_lock(out: str) -> Lock:
    return Lock("Q0001", "http://x?access_token=t", "nb", 1, 1, "/n", "/c", out, "t", "test")


def state(cid: str, index: int, ran_at: float | None, **fields) -> CellState:
    base = {"index": index, "id": cid, "name": "_", "code": "x", "status": "idle",
            "hide_code": True, "defs": [], "errors": [], "output": None,
            "ran_at": ran_at}  # fmt: skip
    return CellState(**{**base, **fields})


@pytest.fixture
def fake(monkeypatch):
    calls = {"scripts": [], "execution": None, "cells": []}

    def execute(lock, script, timeout=None):
        calls["scripts"].append((script, timeout))
        return calls["execution"]

    monkeypatch.setattr(kernel, "execute", execute)
    monkeypatch.setattr(kernel, "read_cells", lambda lock, ids=None: calls["cells"])
    return calls


def test_run_reports_also_ran_by_timestamp(fake, tmp_path: Path, monkeypatch):
    """SPEC 3.4: change+run, then read; `also ran` = other cells that ran after the start."""
    monkeypatch.setattr(cells.time, "time", lambda: 100.0)
    fake["execution"] = Execution(True, False, "", "", {"problem": None, "id": "B", "order": []})
    fake["cells"] = [
        state("Hbol", 0, 50.0), state("MJUe", 1, 50.0), state("A", 2, 99.9),
        state("B", 3, 100.2, console=[("stdout", "hi\n")]),
        state("C", 4, 100.3, status="exception", errors=["exception: boom"]),
    ]  # fmt: skip
    text, code = cells.replace(fake_lock(str(tmp_path)), "B", "y = 2", timeout=30)
    assert text == "cell B · ok\n── stdout ──\nhi\n── also ran ──\nC error"
    assert code == 0 and fake["scripts"][0][1] == 30


def test_run_refusal_and_failure(fake, tmp_path: Path):
    """SPEC 3.4: a rule broken in the kernel is a HermeticError; a failing cell exits 1."""
    lk = fake_lock(str(tmp_path))
    fake["execution"] = Execution(True, False, "", "", {"problem": "no cell Z in …", "id": None})
    with pytest.raises(HermeticError, match="no cell Z"):
        cells.rerun(lk, "Z")
    fake["execution"] = Execution(False, False, "", "Traceback\nStaleCellError: x", None)
    with pytest.raises(HermeticError, match="marimo did not apply the change: StaleCellError"):
        cells.rerun(lk, "B")
    fake["execution"] = Execution(False, False, "", "", {"problem": None, "id": "B", "order": []})
    fake["cells"] = [state("B", 2, None, status="exception", errors=["exception: boom"])]
    text, code = cells.rerun(lk, "B")
    assert text.startswith("cell B · error") and code == 1


def test_timeout_finds_the_new_cell(fake, tmp_path: Path):
    """SPEC 3.4: on timeout the script reports nothing; the new cell is found by position."""
    lk = fake_lock(str(tmp_path))
    fake["execution"] = Execution(False, True, "", "")
    fake["cells"] = [
        state("A", 2, None),
        state("N", 3, None, code="sleep()", status="interrupted"),
        state("B", 4, None),
    ]
    text, code = cells.insert(lk, "sleep()\n", after="A", timeout=5)
    assert text == "cell N · interrupted\ntimed out after 5 s: the cell was interrupted"
    assert code == 1
    text, _ = cells.insert(lk, "sleep()", before="B", timeout=5)
    assert text.startswith("cell N · interrupted")
    with pytest.raises(HermeticError, match="timed out and was interrupted"):
        cells.append(lk, "sleep()", timeout=5)  # the last cell is not ours


def test_eval_renders_value_and_streams(fake, tmp_path: Path):
    """SPEC 3.4 (`nb eval`): the last expression's value, stdout and stderr; nothing saved."""
    lk = fake_lock(str(tmp_path))
    value = Output("text/html", "<pre class='text-xs'>42</pre>")
    fake["execution"] = Execution(True, False, "hello\n", "", None, value)
    assert cells.eval_(lk, "print('hello')\n6 * 7") == ("── value ──\n42\n── stdout ──\nhello", 0)
    fake["execution"] = Execution(False, False, "", "ZeroDivisionError: division by zero\n")
    text, code = cells.eval_(lk, "1/0")
    assert text == "── stderr ──\nZeroDivisionError: division by zero" and code == 1
    fake["execution"] = Execution(True, False, "", "")
    assert cells.eval_(lk, "x = 1") == ("(no value, no output)", 0)
    fake["execution"] = Execution(False, True, "", "")
    assert cells.eval_(lk, "loop()", timeout=3) == ("timed out after 3 s: interrupted", 1)
    with pytest.raises(HermeticError, match="no code on stdin"):
        cells.eval_(lk, " \n")


def test_list_and_show(fake, tmp_path: Path, monkeypatch):
    """SPEC 3.4 (`nb list`, `nb show`): the table; one cell's code and result block."""
    fake["cells"] = [
        state("Hbol", 0, 1.0, code="import os\nclient = 1", defs=["client", "os"]),
        state("MJUe", 1, 1.0, code='mo.md(f"# {QUESTION}")', status="stale"),
        state("A", 2, 1.0, code=cells.wrap("SELECT 1", "sql", "one"), defs=["one"]),
    ]
    text, code = cells.list_cells(fake_lock(str(tmp_path)))
    assert code == 0
    assert text.splitlines() == [
        "#  id    status  kind      first line              defines",
        "1  Hbol  ok      python    import os               client, os",
        '2  MJUe  stale   markdown  mo.md(f"# {QUESTION}")',
        "3  A     ok      sql       SELECT 1                one",
    ]
    monkeypatch.setattr(kernel, "read_cells", lambda lock, ids=None: fake["cells"][2:])
    text, code = cells.show(fake_lock(str(tmp_path)), "A")
    assert text.startswith("── code ──\none = mo.sql(") and text.endswith("\ncell A · ok")
    monkeypatch.setattr(kernel, "read_cells", lambda lock, ids=None: [])
    with pytest.raises(HermeticError, match="no cell Z in the notebook"):
        cells.show(fake_lock(str(tmp_path)), "Z")

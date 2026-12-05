"""`hermetic nb` cell commands (SPEC 3.4, "Cells" and "The result block").

`list`, `show`, `eval`, `append`, `insert`, `replace`, `move`, `rm`, `rerun`. Each function
takes the notebook's `Lock` and returns `(text, exit code)`; `cli` prints the text.

A command that runs a cell makes two `pair execute` calls (SPEC 7): the first checks the
request, applies the change and runs the cell (marimo waits for the run), the second reads every
cell. The cells that ran besides the target (`also ran`) are those whose latest output or
console entry is newer than the start of the first call (`CellState.ran_at`).

Positions 1 and 2 (connection and title cells, SPEC 6.2) are fixed: they cannot be replaced,
moved or removed, and no cell can be put in front of them. The check runs inside the first call
(`placement_problem` is sent with the script), so it sees the notebook as the change does.
"""

import inspect
import keyword
import re
import time
from pathlib import Path

from hermetic.errors import HermeticError
from hermetic.nb import kernel, result
from hermetic.nb.kernel import CellState
from hermetic.nb.lock import Lock

TIMEOUT = 600
KINDS = ("python", "sql", "md")
FIXED = 2  # positions 1 and 2 cannot be replaced, moved or removed
FIRST_LINE = 60

_SQL = re.compile(r"\A\s*(\w+)\s*=\s*mo\.sql\(")
_MD = re.compile(r"\A\s*mo\.md\(")
_TRIPLE = re.compile(r'"""(.*?)"""', re.S)


# --- wrapping and kinds ----------------------------------------------------------------------


def wrap(code: str, kind: str = "python", name: str = "_df") -> str:
    """The cell code for stdin text: as is, `--sql` (`NAME = mo.sql(...)`) or `--md`."""
    text = code.strip("\n").rstrip()
    if not text.strip():
        raise HermeticError("no code on stdin: pipe the cell's code into the command")
    if kind == "python":
        return text
    if kind not in KINDS:
        raise HermeticError(f"unknown cell kind {kind!r}: use python, sql or md")
    if '"""' in text:
        raise HermeticError(f'--{kind} text cannot contain """: write a Python cell instead')
    if kind == "md":
        return f'mo.md(r"""\n{text}\n""")'
    if not name.isidentifier() or keyword.iskeyword(name):
        raise HermeticError(f"--as {name!r} is not a Python name: use e.g. --as sessions")
    return f'{name} = mo.sql(f"""\n{text}\n""", engine=client)'


def kind(code: str) -> str:
    """`sql`, `markdown` or `python`, from the cell's code."""
    if _SQL.match(code):
        return "sql"
    if _MD.match(code):
        return "markdown"
    return "python"


def first_line(code: str) -> str:
    """The first line worth showing: for SQL and markdown cells, of the text inside."""
    text = code
    if kind(code) != "python":
        inner = _TRIPLE.search(code)
        if inner:
            text = inner.group(1)
    line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    return line if len(line) <= FIRST_LINE else line[: FIRST_LINE - 1] + "…"


# --- position rules ---------------------------------------------------------------------------


def placement_problem(order, op, target=None, before=None, after=None):
    """What is wrong with `op` on the notebook whose cell IDs are `order`, or None.

    Runs here (tests) and inside the kernel (sent with the script): plain Python, no imports.
    """
    fixed = 2
    for cell in (target, before, after):
        if cell is not None and cell not in order:
            return f"no cell {cell} in the notebook: see `hermetic nb list` for the IDs"
    if target is not None and op in ("replace", "move", "rm") and order.index(target) < fixed:
        verb = {"replace": "replaced", "move": "moved", "rm": "removed"}[op]
        return (
            f"cell {target} is at position {order.index(target) + 1}: positions 1 and 2 "
            f"(connection and title) cannot be {verb}"
        )
    if op == "move" and target in (before, after):
        return f"cannot move cell {target} next to itself: give another cell"
    if (before is not None and order.index(before) < fixed) or (
        after is not None and order.index(after) < fixed - 1
    ):
        return "nothing can go before position 3 (positions 1 and 2 are fixed): pick a later cell"
    return None


def _anchor(after: str | None, before: str | None) -> None:
    if (after is None) == (before is None):
        raise HermeticError("give exactly one of --after ID or --before ID")


# --- talking to the kernel --------------------------------------------------------------------

_SCRIPT = """\
import json as _json
import marimo._code_mode as _cm

{rules}

async with _cm.get_context() as _ctx:
    _order = list(_ctx.cells.keys())
    _id = {target!r}
    _problem = _placement_problem(_order, {op!r}, {target!r}, {before!r}, {after!r})
    if _problem is None:
{body}
print({marker!r} + _json.dumps({{
    "problem": _problem, "id": _id, "order": list(_ctx.cells.keys())
}}))
"""

_BODIES = {
    "create": "_id = _ctx.create_cell({code!r}, before={before!r}, after={after!r}, "
    "hide_code=True)\n_ctx.run_cell(_id)",
    "replace": "_ctx.cells[_id].code  # marimo refuses edits to cells not read first\n"
    "_ctx.edit_cell(_id, {code!r}, hide_code=True)\n_ctx.run_cell(_id)",
    "rerun": "_ctx.run_cell(_id)",
    "move": "_ctx.move_cell(_id, before={before!r}, after={after!r})",
    "rm": "_ctx.delete_cell(_id)",
}


def script(op, target=None, before=None, after=None, code=None) -> str:
    """The code-mode script of a change: check the rules, change, run, report."""
    body = _BODIES["create" if op in ("append", "insert") else op].format(
        code=code, before=before, after=after
    )
    rules = inspect.getsource(placement_problem).replace(
        "def placement_problem", "def _placement_problem", 1
    )
    return _SCRIPT.format(
        rules=rules,
        op=op,
        target=target,
        before=before,
        after=after,
        body="\n".join(" " * 8 + line for line in body.splitlines()),
        marker=kernel.MARKER,
    )


def _change(lock: Lock, op: str, timeout: float | None = None, **args) -> kernel.Execution:
    execution = kernel.execute(lock, script(op, **args), timeout=timeout)
    payload = execution.payload
    if isinstance(payload, dict) and payload.get("problem"):
        raise HermeticError(payload["problem"])
    if payload is None and not execution.timed_out:
        detail = (execution.stderr.strip().splitlines() or ["no result"])[-1]
        raise HermeticError(f"marimo did not apply the change: {detail}")
    return execution


def _images(lock: Lock) -> Path:
    return Path(lock.out) / "cells"


def _locate(cells: list[CellState], op: str, target, before, after, code) -> CellState:
    """The cell a timed-out change was about (its script never reported the new ID)."""
    ids = [c.id for c in cells]
    found = None
    if op in ("replace", "rerun"):
        found = cells[ids.index(target)] if target in ids else None
    elif op == "append":
        found = cells[-1] if cells else None
    elif after in ids and ids.index(after) + 1 < len(cells):
        found = cells[ids.index(after) + 1]
    elif before in ids and ids.index(before) > 0:
        found = cells[ids.index(before) - 1]
    if found is None or (code is not None and found.code.strip() != code.strip()):
        raise HermeticError("the cell timed out and was interrupted: see `hermetic nb list`")
    return found


def _run(lock, op, timeout, target=None, before=None, after=None, code=None) -> tuple[str, int]:
    """Change and run (first call), then read the cells and build the result block."""
    started = time.time()
    execution = _change(lock, op, timeout, target=target, before=before, after=after, code=code)
    cells = kernel.read_cells(lock)
    if execution.payload is not None:
        [cell] = [c for c in cells if c.id == execution.payload["id"]]
    else:
        cell = _locate(cells, op, target, before, after, code)
    also_ran = [c for c in cells if c.id != cell.id and c.ran_at and c.ran_at >= started]
    text = result.block(cell, _images(lock), also_ran)
    if execution.timed_out:
        text += f"\ntimed out after {timeout:g} s: the cell was interrupted"
    return text, result.exit_code(cell)


# --- commands ---------------------------------------------------------------------------------


def list_cells(lock: Lock) -> tuple[str, int]:
    """`nb list`: position, ID, status, kind, first line, names defined."""
    rows = [("#", "id", "status", "kind", "first line", "defines")]
    for cell in kernel.read_cells(lock):
        rows.append((
            str(cell.index + 1), cell.id, result.status(cell), kind(cell.code),
            first_line(cell.code), ", ".join(cell.defs),
        ))  # fmt: skip
    widths = [max(len(row[i]) for row in rows) for i in range(5)]
    lines = ["  ".join([*(v.ljust(w) for v, w in zip(row, widths, strict=False)), row[5]])
             for row in rows]  # fmt: skip
    return "\n".join(line.rstrip() for line in lines), 0


def show(lock: Lock, cell_id: str) -> tuple[str, int]:
    """`nb show ID`: the cell's code and its last result block, without running it."""
    found = kernel.read_cells(lock, [cell_id])
    if not found:
        raise HermeticError(
            f"no cell {cell_id} in the notebook: see `hermetic nb list` for the IDs"
        )
    cell = found[0]
    text = f"── code ──\n{cell.code}\n" + result.block(cell, _images(lock))
    return text, result.exit_code(cell)


def eval_(lock: Lock, code: str, timeout: float | None = TIMEOUT) -> tuple[str, int]:
    """`nb eval`: run code in the kernel's scratchpad (not a cell, nothing saved).

    The value of the last expression is marimo's (`pair execute`'s `output`), rendered like a
    cell output.
    """
    if not code.strip():
        raise HermeticError("no code on stdin: pipe the code into the command")
    execution = kernel.execute(lock, code, timeout=timeout)
    if execution.timed_out:
        return f"timed out after {timeout:g} s: interrupted", 1
    scratch = CellState(
        index=-1, id="eval", name="", code=code, status="idle", hide_code=True, defs=[],
        errors=[], output=execution.output,
    )  # fmt: skip
    parts = []
    value = result.render_output(scratch, _images(lock))
    if value:
        parts += ["── value ──", value]
    for channel, text in (("stdout", execution.stdout), ("stderr", execution.stderr)):
        if text.strip():
            parts += [f"── {channel} ──", result.clip(text.rstrip())]
    return "\n".join(parts) or "(no value, no output)", 0 if execution.succeeded else 1


def append(
    lock: Lock, code: str, kind: str = "python", as_: str = "_df", timeout: float = TIMEOUT
) -> tuple[str, int]:
    """`nb append`: a new cell at the end, run."""
    return _run(lock, "append", timeout, code=wrap(code, kind, as_))


def insert(
    lock: Lock,
    code: str,
    *,
    after: str | None = None,
    before: str | None = None,
    kind: str = "python",
    as_: str = "_df",
    timeout: float = TIMEOUT,
) -> tuple[str, int]:
    """`nb insert --after ID | --before ID`: a new cell there, run."""
    _anchor(after, before)
    return _run(lock, "insert", timeout, before=before, after=after, code=wrap(code, kind, as_))


def replace(
    lock: Lock,
    cell_id: str,
    code: str,
    kind: str = "python",
    as_: str = "_df",
    timeout: float = TIMEOUT,
) -> tuple[str, int]:
    """`nb replace ID`: new code for the cell (hidden), run."""
    return _run(lock, "replace", timeout, target=cell_id, code=wrap(code, kind, as_))


def rerun(lock: Lock, cell_id: str, timeout: float = TIMEOUT) -> tuple[str, int]:
    """`nb rerun ID`: run the cell again."""
    return _run(lock, "rerun", timeout, target=cell_id)


def move(
    lock: Lock, cell_id: str, *, after: str | None = None, before: str | None = None
) -> tuple[str, int]:
    """`nb move ID --after ID | --before ID`: reorder only, nothing runs."""
    _anchor(after, before)
    order = _change(lock, "move", target=cell_id, before=before, after=after).payload["order"]
    return f"cell {cell_id} moved to position {order.index(cell_id) + 1}", 0


def rm(lock: Lock, cell_id: str) -> tuple[str, int]:
    """`nb rm ID`: delete the cell; cells that ran because of it are listed."""
    started = time.time()
    _change(lock, "rm", target=cell_id)
    also_ran = [c for c in kernel.read_cells(lock) if c.ran_at and c.ran_at >= started]
    text = f"cell {cell_id} removed"
    if also_ran:
        text += "\n── also ran ──\n" + " · ".join(f"{c.id} {result.status(c)}" for c in also_ran)
    return text, 0

"""Talking to a running notebook kernel through `marimo pair execute` (SPEC 3.10).

Verified with marimo 0.26.1 (DECISIONS 2026-12-05, "nb foundation"):

- A script sent with `pair execute` runs in the kernel's scratchpad, not as a cell. In it,
  `marimo._code_mode` gives `ctx`, whose mutations (create, edit, delete, move, run) are
  applied when the `async with` block exits, and that exit waits until the queued cells have
  run. So when `execute` returns, the cells it ran have finished.
- Outputs read through `ctx` are a snapshot taken when the call starts. A cell's output is
  therefore read in a *second* call (`read_cells`), never in the call that ran it.
- A cell's stdout is also echoed in the call's stdout; a failing cell makes the call report
  `"outcome": "failed"`, exit 1, with the traceback in its stderr.
- If the client disconnects, marimo interrupts the kernel: the running cell ends with status
  `interrupted`. `execute(..., timeout=...)` relies on this.
- `pair list` without `--url` may not find the server; always pass the URL from the lock.
- The call's JSON `output` is the value of the script's last expression, rendered by marimo
  (e.g. `text/html` `<pre>42</pre>`), or null: `Execution.output` (`nb eval`).
- Every output and console entry carries the time it was produced; a cell's latest one is
  `CellState.ran_at`, so the cells that ran during a call are those with `ran_at` after its
  start (`also ran`).
- If hermetic itself is stopped (Ctrl-C) during a call, the `uvx` process group is stopped as on
  timeout, so the cell is interrupted too, and the exception is re-raised.
"""

import contextlib
import json
import os
import signal
import subprocess
from dataclasses import dataclass, field
from typing import Any

from hermetic import MARIMO
from hermetic.errors import HermeticError
from hermetic.nb.lock import Lock

MARKER = "@@hermetic@@"


@dataclass(frozen=True)
class Output:
    mimetype: str
    data: str


@dataclass(frozen=True)
class Execution:
    """The result of one `pair execute` call."""

    succeeded: bool  # False if marimo reported a failure (a cell raised) or it timed out
    timed_out: bool  # the call was stopped after `timeout` seconds (the cell is interrupted)
    stdout: str  # the kernel's stdout during the call, without MARKER lines
    stderr: str
    payload: Any = None  # the JSON a script printed after MARKER (the last one), or None
    output: Output | None = None  # the value of the script's last expression, if any


@dataclass(frozen=True)
class CellState:
    """One cell as read from the kernel."""

    index: int  # position in the notebook, 0-based
    id: str
    name: str
    code: str
    status: str  # marimo's: idle, queued, running, exception, interrupted, stale, disabled, ...
    hide_code: bool
    defs: list[str]
    errors: list[str]  # "kind: message"
    output: Output | None
    console: list[tuple[str, str]] = field(default_factory=list)  # (stdout|stderr, text)
    ran_at: float | None = None  # time of its latest output or console entry (time.time())


def literal(value: Any) -> str:
    """A Python literal for `value`, to put strings, IDs and lists into scripts safely."""
    return repr(value)


def execute(lock: Lock, script: str, timeout: float | None = None) -> Execution:
    """Run a code-mode script in the kernel of `lock`.

    On timeout the whole `uvx` process group is stopped, which disconnects the client, so
    marimo interrupts whatever the script was running.
    """
    argv = [*MARIMO, "pair", "execute", "--url", lock.url, "--notebook", lock.notebook_id,
            "--file", "-"]  # fmt: skip
    try:
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
    except FileNotFoundError as exc:
        raise HermeticError("uvx was not found on PATH: install uv") from exc
    try:
        out, err = proc.communicate(script, timeout=timeout)
    except subprocess.TimeoutExpired:
        stop(proc)
        return Execution(False, True, "", "")
    except BaseException:  # Ctrl-C or any other exit: don't leave the cell running
        stop(proc)
        raise
    return parse(out, err)


def stop(proc: subprocess.Popen) -> None:
    """Stop the process group of a `pair execute` client (SIGTERM, then SIGKILL after 10 s)."""
    with contextlib.suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGTERM)
    try:
        proc.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        proc.communicate()


def parse(out: str, err: str) -> Execution:
    """Parse `pair execute`'s JSON result (its stdout)."""
    try:
        result = json.loads(out)
    except ValueError as exc:
        detail = (err.strip().splitlines() or out.strip().splitlines() or ["no output"])[-1]
        raise HermeticError(f"marimo pair execute failed: {detail}") from exc
    lines = (result.get("stdout") or "").splitlines(keepends=True)
    payload = None
    raw = result.get("output")
    output = None
    if isinstance(raw, dict) and raw.get("data"):
        output = Output(str(raw.get("mimetype") or "text/plain"), str(raw["data"]))
    kept = []
    for line in lines:
        if line.startswith(MARKER):
            payload = json.loads(line[len(MARKER) :])
        else:
            kept.append(line)
    return Execution(
        succeeded=bool(result.get("success")),
        timed_out=False,
        stdout="".join(kept),
        stderr=result.get("stderr") or "",
        payload=payload,
        output=output,
    )


READ_CELLS = """\
import json as _json
import marimo._code_mode as _cm

def _plain(value):
    return getattr(value, "value", value)

def _ran_at(cell):
    _stamps = [_o.timestamp for _o in [cell.output, *cell.console_outputs] if _o is not None]
    return max(_stamps) if _stamps else None

async with _cm.get_context() as _ctx:
    _wanted = {ids}
    _cells = []
    for _index, _cell in enumerate(_ctx.cells.values()):
        if _wanted is not None and _cell.id not in _wanted:
            continue
        _node = _ctx.graph.cells.get(_cell.id)
        _out = _cell.output
        _cells.append({{
            "index": _index,
            "id": _cell.id,
            "name": _cell.name,
            "code": _cell.code,
            "status": str(_plain(_cell.status)),
            "hide_code": bool(_cell.config.hide_code),
            "defs": sorted(_node.defs) if _node is not None else [],
            "errors": [f"{{_e.kind}}: {{_e.msg}}" for _e in _cell.errors],
            "output": None if _out is None else {{
                "mimetype": str(_out.mimetype), "data": str(_out.data)
            }},
            "console": [[str(_plain(_c.channel)), str(_c.data)] for _c in _cell.console_outputs],
            "ran_at": _ran_at(_cell),
        }})
    print({marker!r} + _json.dumps(_cells))
"""


def read_cells(lock: Lock, ids: list[str] | None = None) -> list[CellState]:
    """The cells of the notebook in order (only `ids` if given), with their last results."""
    execution = execute(lock, READ_CELLS.format(ids=literal(ids and set(ids)), marker=MARKER))
    if not isinstance(execution.payload, list):
        detail = (execution.stderr.strip().splitlines() or ["no result"])[-1]
        raise HermeticError(f"cannot read the notebook's cells: {detail}")
    return [
        CellState(
            index=c["index"],
            id=c["id"],
            name=c["name"],
            code=c["code"],
            status=c["status"],
            hide_code=c["hide_code"],
            defs=c["defs"],
            errors=c["errors"],
            output=None if c["output"] is None else Output(**c["output"]),
            console=[(channel, text) for channel, text in c["console"]],
            ran_at=c.get("ran_at"),
        )
        for c in execution.payload
    ]

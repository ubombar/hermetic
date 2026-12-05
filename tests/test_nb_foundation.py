"""SPEC 3.10: the `nb` foundation (lock, kernel protocol, result block), without a server.

Samples are shaped like what marimo 0.26.1 returned in the verification of 2026-12-05.
"""

import html
import json
import os
import subprocess
import time
from pathlib import Path

import pytest

from hermetic.errors import HermeticError
from hermetic.nb import kernel, lock, result
from hermetic.nb.kernel import CellState, Output


def sample_lock(pid: int, **fields) -> lock.Lock:
    return lock.Lock(
        **{
            "question": "Q0001",
            "url": "http://localhost:1234?access_token=t",
            "notebook_id": "nb-1",
            "pid": pid,
            "port": 1234,
            "notebook": "/r/.hermetic/workspaces/Q0001/notebook.py",
            "checkout": "/r",
            "out": "/tmp/out",
            "started_at": "2026-12-05T10:00:00Z",
            "hermetic_version": "0.9.0",
            **fields,
        }
    )


def test_lock_roundtrip_mode_and_staleness(tmp_path: Path):
    ws = tmp_path / "Q0001"
    ws.mkdir()
    written = lock.write(ws, sample_lock(os.getpid()))
    assert written == ws / "notebook.lock" and not written.stat().st_mode & 0o077
    assert lock.read(ws) == sample_lock(os.getpid())
    lock.write(ws, sample_lock(2**22 + 12345))  # above any default pid_max: not alive
    assert lock.read(ws) is None
    with pytest.raises(HermeticError, match="not running: start it with `hermetic nb start`"):
        lock.require(ws, "Q0001")


def test_lock_remove_only_own(tmp_path: Path):
    ws = tmp_path / "Q0001"
    ws.mkdir()
    lock.write(ws, sample_lock(os.getpid()))
    lock.remove(ws, 1)  # another kernel's pid: kept
    assert (ws / "notebook.lock").exists()
    lock.remove(ws, os.getpid())
    assert not (ws / "notebook.lock").exists()


def test_find_all_covers_main_checkout_and_worktrees(tmp_path: Path):
    main = tmp_path / ".hermetic/workspaces/Q0001"
    agent = tmp_path / ".claude/worktrees/q0002/.hermetic/workspaces/Q0002"
    stale = tmp_path / ".claude/worktrees/q0003/.hermetic/workspaces/Q0003"
    for folder in (main, agent, stale):
        folder.mkdir(parents=True)
    lock.write(main, sample_lock(os.getpid()))
    lock.write(agent, sample_lock(os.getpid(), question="Q0002"))
    lock.write(stale, sample_lock(2**22 + 12345, question="Q0003"))
    assert [found.question for found in lock.find_all(tmp_path)] == ["Q0001", "Q0002"]


def pair_result(stdout: str, success: bool = True, stderr: str = "", output=None) -> str:
    return json.dumps(
        {
            "success": success,
            "outcome": "succeeded" if success else "failed",
            "output": output,
            "stdout": stdout,
            "stderr": stderr,
            "notebook": {"id": "nb-1"},
        }  # fmt: skip
    )


def test_parse_extracts_payload_and_keeps_cell_stdout():
    out = pair_result(f'hello\ncreated and ran cell \'FjMc\'\n{kernel.MARKER}{{"id": "FjMc"}}\n')
    execution = kernel.parse(out, "")
    assert execution.succeeded and execution.payload == {"id": "FjMc"}
    assert execution.stdout == "hello\ncreated and ran cell 'FjMc'\n"
    failed = kernel.parse(pair_result("", success=False, stderr="Traceback ..."), "")
    assert not failed.succeeded and failed.stderr == "Traceback ..."
    with pytest.raises(HermeticError, match="pair execute failed: no notebook found"):
        kernel.parse("not json", "warning\nno notebook found")


def test_parse_keeps_the_last_expression_output():
    """SPEC 3.4 (`nb eval`): the value of the script's last expression, as marimo renders it."""
    value = {"mimetype": "text/html", "data": "<pre class='text-xs'>42</pre>"}
    assert kernel.parse(pair_result("", output=value), "").output == Output(**value)
    assert kernel.parse(pair_result(""), "").output is None


def test_execute_stops_the_client_when_interrupted(tmp_path: Path, monkeypatch):
    """SPEC 3.4: when the command itself is stopped (Ctrl-C), the `pair execute` client's
    process group is stopped too (so marimo interrupts the cell), and the exception goes on."""
    pidfile = tmp_path / "pid"
    monkeypatch.setattr(
        kernel, "MARIMO", ["sh", "-c", f"sleep 60 & echo $! > {pidfile}; wait", "sh"]
    )

    class Interrupted(subprocess.Popen):
        def communicate(self, input=None, timeout=None):
            if input is None:  # the cleanup's call
                return super().communicate(timeout=timeout)
            for _ in range(100):
                if pidfile.exists() and pidfile.read_text().strip():
                    break
                time.sleep(0.05)
            raise KeyboardInterrupt

    monkeypatch.setattr(kernel.subprocess, "Popen", Interrupted)
    with pytest.raises(KeyboardInterrupt):
        kernel.execute(sample_lock(1), "1")
    child = int(pidfile.read_text())
    for _ in range(100):
        if not lock.alive(child):
            break
        time.sleep(0.05)
    assert not lock.alive(child)


def marimo_table(rows: list[dict], total: int) -> str:
    """Escaped the way marimo 0.26.1 does: HTML entities around a JSON-encoded JSON string."""
    data = html.escape(json.dumps(json.dumps(rows)), quote=True).replace("'", "&#x27;")
    return (
        "<marimo-ui-element object-id='FjMc-0'><marimo-table data-initial-value='&#91;&#93;' "
        f"data-label='null' data-data='{data}' data-total-rows='{total}' "
        "data-total-columns='2'></marimo-table></marimo-ui-element>"
    )


def cell(**fields) -> CellState:
    base = {"index": 2, "id": "FjMc", "name": "_", "code": "df", "status": "idle",
            "hide_code": True, "defs": ["df"], "errors": [], "output": None,
            "console": []}  # fmt: skip
    return CellState(**{**base, **fields})


def test_block_renders_table_stdout_and_also_ran(tmp_path: Path):
    rows = [{"a": i, "b": i * i} for i in range(25)]
    table = Output("text/html", marimo_table(rows, 5000))
    text = result.block(
        cell(output=table, console=[("stdout", "hello from stdout\n")]),
        tmp_path,
        also_ran=[cell(id="XOeZ"), cell(id="TVaT", status="exception", errors=["runtime: x"])],
    )
    lines = text.splitlines()
    assert lines[0] == "cell FjMc · ok" and lines[1] == "── output ──"
    assert lines[2].split() == ["a", "b"] and lines[3].split() == ["0", "0"]
    assert "… (5000 rows in total, 20 shown)" in text
    assert "── stdout ──\nhello from stdout" in text
    assert text.endswith("── also ran ──\nXOeZ ok · TVaT error")


def test_block_markdown_error_and_image(tmp_path: Path):
    md = Output(
        "text/markdown",
        '<span class="markdown prose"><span class="paragraph">'
        "<strong>Rows:</strong> 30</span></span>",
    )
    assert result.block(cell(output=md), tmp_path) == "cell FjMc · ok\n── output ──\nRows: 30"
    failed = cell(
        status="exception",
        output=Output("application/vnd.marimo+error", "[MarimoExceptionRaisedError(...)]"),
        errors=["runtime: ZeroDivisionError: division by zero"],
        console=[("stderr", "Traceback (most recent call last):\n  ...\nZeroDivisionError\n")],
    )
    text = result.block(failed, tmp_path)
    assert text.startswith("cell FjMc · error\n── stderr ──\nTraceback")
    assert text.endswith("── error ──\nruntime: ZeroDivisionError: division by zero")
    assert result.exit_code(failed) == 1 and result.exit_code(cell()) == 0
    png = Output("image/png", "data:image/png;base64,iVBORw0KGgo=")
    assert result.block(cell(output=png), tmp_path).endswith(
        f"image saved to {tmp_path}/cell-FjMc.png"
    )
    assert (tmp_path / "cell-FjMc.png").read_bytes().startswith(b"\x89PNG")


def test_clip_and_unknown_status():
    assert result.clip("x" * 10, 4) == "xxxx\n… (6 more characters)"
    assert result.status(cell(status="interrupted")) == "interrupted"
    assert result.status(cell(status="stale")) == "stale"

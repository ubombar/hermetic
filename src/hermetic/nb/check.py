"""`hermetic nb check`: run the saved notebook the way `hermetic run` would (SPEC 3.4).

`marimo export html --sandbox` with `HERMETIC_RUN=check`, `HERMETIC_DB=scratch_<id>` and a
temporary `HERMETIC_OUT`; the HTML goes to a temporary folder too, so nothing is recorded in
the repository. Works with or without a running kernel.

marimo 0.26.1's own output only says `MarimoExceptionRaisedError: <message>` per failing
cell, without saying which cell. The exported HTML, however, embeds the notebook (`"notebook":
{"cells": [...]}`, in order) and the session (`"session": {"cells": [...]}`, with each cell's
outputs; an error output has `ename`, `evalue` and a `traceback` as highlighted HTML). The
failing cells are read from there; if that fails, the tail of marimo's output is shown.

Export also writes marimo's session snapshot to `__marimo__/session/` next to the notebook
(no option turns it off in 0.26.1); that folder is ignored by git (SPEC 3.1).
"""

import json
import subprocess
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermetic import MARIMO
from hermetic.nb.result import clip, html_text
from hermetic.repo import Repo, workspace_id

TAIL_LINES = 30
# A cell skipped because a cell it depends on failed (or called mo.stop): not a failure itself.
NOT_RUN = ("ancestor",)


@dataclass(frozen=True)
class Failure:
    position: int  # 1-based, as `nb list` shows it
    first_line: str
    error: str  # traceback text, or "kind: message"


def check(cwd: Path, ws: str, env: Mapping[str, str]) -> tuple[bool, str]:
    """Run the saved notebook; (True, "ok") or (False, which cells failed and why)."""
    ws = workspace_id(ws)
    repo = Repo.find(cwd)
    notebook = repo.require_notebook(ws)
    with tempfile.TemporaryDirectory(prefix=f"hermetic-check-{ws.lower()}-") as tmp:
        out = Path(tmp) / "out"
        out.mkdir()
        report = Path(tmp) / "report.html"
        check_env = {
            **env,
            "HERMETIC_QUESTION": ws,
            "HERMETIC_RUN": "check",
            "HERMETIC_DB": f"scratch_{ws.lower()}",
            "HERMETIC_OUT": str(out),
        }
        argv = [*MARIMO, "export", "html", "--sandbox", repo.relative(notebook), "-o", str(report)]
        try:
            proc = subprocess.run(
                argv,
                cwd=repo.root,
                env=check_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                errors="replace",
            )
        except FileNotFoundError:
            return False, "uvx was not found on PATH: install uv"
        if proc.returncode == 0:
            return True, "ok"
        html = report.read_text(encoding="utf-8", errors="replace") if report.is_file() else ""
    return False, describe(html, proc.stdout, proc.returncode)


def describe(html: str, output: str, exit_code: int) -> str:
    """The text for a failed check: the failing cells from the HTML, else marimo's output."""
    parsed = failures(html)
    if parsed:
        failed, not_run = parsed
        if failed:
            return format_failures(failed, not_run)
    lines = output.rstrip().splitlines()[-TAIL_LINES:]
    head = f"failed: marimo exited with code {exit_code}"
    return head + ("\n── marimo output ──\n" + clip("\n".join(lines)) if lines else "")


def _embedded(html: str, key: str) -> Any:
    marker = f'"{key}": '
    start = html.find(marker + "{")
    if start < 0:
        return None
    try:
        value, _ = json.JSONDecoder().raw_decode(html, start + len(marker))
    except ValueError:
        return None
    return value


def failures(html: str) -> tuple[list[Failure], list[int]] | None:
    """(failing cells, positions of cells not run because of them), or None if unreadable."""
    notebook = _embedded(html, "notebook")
    session = _embedded(html, "session")
    try:
        order = [(cell["id"], cell.get("code") or "") for cell in notebook["cells"]]
        outputs = {cell["id"]: cell.get("outputs") or [] for cell in session["cells"]}
    except (TypeError, KeyError):
        return None
    failed: list[Failure] = []
    not_run: list[int] = []
    for position, (cell_id, code) in enumerate(order, start=1):
        errors = [o for o in outputs.get(cell_id, []) if o.get("type") == "error"]
        if not errors:
            continue
        if all(str(e.get("ename", "")).lower().startswith(NOT_RUN) for e in errors):
            not_run.append(position)
            continue
        first_line = next((line for line in code.splitlines() if line.strip()), "")
        failed.append(Failure(position, first_line, "\n".join(_error_text(e) for e in errors)))
    return failed, not_run


def _error_text(error: dict) -> str:
    traceback = "\n".join(html_text(t) for t in error.get("traceback") or []).strip()
    if traceback:
        return traceback
    return f"{error.get('ename', 'error')}: {str(error.get('evalue', '')).strip()}"


def format_failures(failed: list[Failure], not_run: list[int]) -> str:
    count = f"{len(failed)} cell" + ("s" if len(failed) != 1 else "")
    lines = [f"failed: {count}"]
    for failure in failed:
        lines.append(f"── cell {failure.position} · error ── {failure.first_line}".rstrip())
        lines.append(clip(failure.error))
    if not_run:
        lines.append("── not run (a cell they depend on failed) ──")
        lines.append(", ".join(f"cell {position}" for position in not_run))
    return "\n".join(lines)

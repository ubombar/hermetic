"""The text block the agent reads after a cell runs (SPEC 3.10, "Result block").

```
cell FjMc · ok
── output ──
     a    b
 0   0    0
 …   (30 rows in total)
── stdout ──
hello from stdout
── also ran ──
XOeZ ok · TVaT error
```

Outputs, as marimo 0.26.1 sends them (verified, DECISIONS 2026-12-05):

- DataFrames: `text/html` with a `<marimo-table>` element. Its `data-data` attribute is an
  HTML-escaped JSON string holding a JSON list of row objects (the first page only), and
  `data-total-rows` the full count. Rendered as a text table.
- `mo.md`: `text/markdown` holding HTML. Rendered as text.
- Errors: `application/vnd.marimo+error`; the cell's `errors` ("kind: message") and its stderr
  are shown instead.
- Images (`image/png`, `image/svg+xml`, as data URLs): saved to a file, its path shown.
"""

import base64
import html
import json
import re
from html.parser import HTMLParser
from pathlib import Path

from hermetic.nb.kernel import CellState, Output

MAX_ROWS = 20
MAX_CHARS = 4000
STATUS = {"idle": "ok", "exception": "error"}  # the rest are shown as marimo names them


def status(cell: CellState) -> str:
    if cell.errors and cell.status == "idle":
        return "error"
    return STATUS.get(cell.status, cell.status)


def exit_code(cell: CellState) -> int:
    """0 if the cell ran fine, 1 otherwise (hermetic's own failures exit 2, in `cli`)."""
    return 0 if status(cell) == "ok" else 1


def clip(text: str, limit: int = MAX_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + f"\n… ({len(text) - limit} more characters)"


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in ("br", "p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "pre"):
            self.parts.append("\n")
        if tag == "li":
            self.parts.append("- ")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def html_text(markup: str) -> str:
    parser = _Text()
    parser.feed(markup)
    text = "".join(parser.parts)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _attribute(markup: str, name: str) -> str | None:
    match = re.search(rf"{name}='([^']*)'", markup) or re.search(rf'{name}="([^"]*)"', markup)
    return html.unescape(match.group(1)) if match else None


def table_rows(markup: str) -> tuple[list[dict], int | None] | None:
    """The rows and total row count of a `<marimo-table>`, or None if it is not one."""
    if "<marimo-table" not in markup:
        return None
    raw = _attribute(markup, "data-data")
    if raw is None:
        return None
    try:
        value = json.loads(raw)
        rows = json.loads(value) if isinstance(value, str) else value
    except ValueError:
        return None
    if not isinstance(rows, list):
        return None
    total = _attribute(markup, "data-total-rows")
    return rows, int(total) if total and total.isdigit() else None


def text_table(rows: list[dict], total: int | None, max_rows: int = MAX_ROWS) -> str:
    if not rows:
        return "(empty table)" if not total else f"({total} rows, none sent)"
    columns = list(rows[0].keys())
    shown = rows[:max_rows]
    cells = [[str(c) for c in columns]] + [[str(r.get(c, "")) for c in columns] for r in shown]
    widths = [max(len(row[i]) for row in cells) for i in range(len(columns))]
    lines = ["  ".join(v.rjust(w) for v, w in zip(row, widths, strict=True)) for row in cells]
    count = total if total is not None else len(rows)
    if count > len(shown):
        lines.append(f"… ({count} rows in total, {len(shown)} shown)")
    return "\n".join(lines)


def save_image(output: Output, cell_id: str, image_dir: Path) -> Path | None:
    match = re.match(r"data:image/(png|svg\+xml);base64,(.*)", output.data, re.S)
    if not match:
        return None
    suffix = "png" if match.group(1) == "png" else "svg"
    image_dir.mkdir(parents=True, exist_ok=True)
    target = image_dir / f"cell-{cell_id}.{suffix}"
    target.write_bytes(base64.b64decode(match.group(2)))
    return target


def render_output(cell: CellState, image_dir: Path) -> str | None:
    output = cell.output
    if output is None or output.mimetype == "application/vnd.marimo+error":
        return None
    if output.mimetype.startswith("image/"):
        saved = save_image(output, cell.id, image_dir)
        return f"image saved to {saved}" if saved else f"{output.mimetype} output, not shown"
    if output.mimetype == "text/html":
        table = table_rows(output.data)
        if table is not None:
            return text_table(*table)
        return clip(html_text(output.data)) or None
    if output.mimetype == "text/markdown":
        return clip(html_text(output.data)) or None
    if output.mimetype.startswith("text/") or output.mimetype == "application/json":
        return clip(output.data) or None
    return f"{output.mimetype} output ({len(output.data)} characters), not shown"


def block(cell: CellState, image_dir: Path, also_ran: list[CellState] | None = None) -> str:
    """The full result block of one cell, plus the other cells that ran with it."""
    parts = [f"cell {cell.id} · {status(cell)}"]
    rendered = render_output(cell, image_dir)
    if rendered:
        parts += ["── output ──", rendered]
    for channel in ("stdout", "stderr"):
        text = "".join(t for c, t in cell.console if c == channel).rstrip()
        if text:
            parts += [f"── {channel} ──", clip(text)]
    if cell.errors:
        parts += ["── error ──", *cell.errors]
    if also_ran:
        parts += ["── also ran ──", " · ".join(f"{c.id} {status(c)}" for c in also_ran)]
    return "\n".join(parts)

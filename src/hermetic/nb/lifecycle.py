"""`hermetic nb start | stop | open`: the notebook kernel's lifecycle (SPEC 3.4).

`start` launches a background hermetic process (`python -m hermetic.nb.lifecycle serve`), in a
session of its own, which owns the kernel:

1. it starts `marimo edit --sandbox --headless` on a free port, in its own process group, with
   output to `<tmp>/hermetic/<ID>/marimo.log` (the background process writes there too);
2. it attaches once over the websocket so marimo creates the notebook session, and finds the
   notebook ID with `pair list --url` (retried: the listing can be empty for a moment);
3. it runs every cell once, so the kernel matches the notebook, then writes the lock;
4. it waits. SIGTERM (`nb stop`) stops marimo's process group and removes the lock; if marimo
   exits on its own, the lock is removed too.

`start` itself checks ClickHouse first (the query log, `scratch_<id>`), then waits for the lock,
or reports the background process's error from the log if it dies.
"""

import asyncio
import contextlib
import json
import os
import re
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import websockets

from hermetic import MARIMO, __version__, clickhouse
from hermetic.errors import HermeticError
from hermetic.nb import kernel, lock, result
from hermetic.repo import Repo, workspace_id

URL = re.compile(r"https?://\S+access_token=[\w-]+")
STARTUP_TIMEOUT_S = 300  # the first start builds the sandbox environment
RUN_ALL_TIMEOUT_S = 600  # running every cell once; slower cells are interrupted
START_TIMEOUT_S = STARTUP_TIMEOUT_S + RUN_ALL_TIMEOUT_S + 60
STOP_TIMEOUT_S = 30
ERROR_PREFIX = "hermetic error: "  # how the background process reports its own error in the log

RUN_ALL = """\
import marimo._code_mode as _cm

async with _cm.get_context() as _ctx:
    for _cell in list(_ctx.cells.values()):
        _ctx.run_cell(_cell.id)
"""


@dataclass(frozen=True)
class Summary:
    cells: int
    failed: int  # cells whose status is not `ok` after the first run
    already_running: bool  # a live lock existed: nothing was started


def base_dir(ws: str) -> Path:
    return Path(tempfile.gettempdir()) / "hermetic" / ws


def out_dir(ws: str) -> Path:
    """HERMETIC_OUT of the live kernel: outside the repository, so it never dirties the tree."""
    return base_dir(ws) / "nb"


def log_path(ws: str) -> Path:
    return base_dir(ws) / "marimo.log"


def database(ws: str) -> str:
    return f"scratch_{ws.lower()}"


def prepare_database(env: Mapping[str, str], name: str) -> None:
    """The query log must work (`hermetic run` needs it: say so now) and the scratch database
    must exist."""
    client = clickhouse.Connection.from_env(env).client()
    clickhouse.check_query_log(client)
    clickhouse.create_database(client, name, if_not_exists=True)


def kernel_env(env: Mapping[str, str], ws: str) -> dict[str, str]:
    return {
        **env,
        "HERMETIC_QUESTION": ws,
        "HERMETIC_RUN": "explore",
        "HERMETIC_DB": database(ws),
        "HERMETIC_OUT": str(out_dir(ws)),
    }


def cell_count(notebook: Path) -> int:
    pattern = re.compile(r"@app\.(cell|function|class_definition)\b")
    return sum(1 for line in notebook.read_text(encoding="utf-8").splitlines()
               if pattern.match(line))  # fmt: skip


def summarize(cells: list[kernel.CellState], already_running: bool) -> Summary:
    failed = sum(1 for c in cells if result.status(c) != "ok")
    return Summary(len(cells), failed, already_running)


# --- start ---------------------------------------------------------------------------------


def start(
    cwd: Path,
    ws: str,
    env: Mapping[str, str],
    prepare: Callable[[Mapping[str, str], str], None] = prepare_database,
    timeout: float = START_TIMEOUT_S,
) -> tuple[lock.Lock, Summary]:
    """Start the kernel of <ID> in the background, or return the one already running.

    `prepare` checks ClickHouse; tests without a ClickHouse server replace it.
    """
    ws = workspace_id(ws)
    repo = Repo.find(cwd)
    repo.require_notebook(ws)
    workspace = repo.workspace(ws)
    running = lock.read(workspace)
    if running is not None:
        return running, summarize(kernel.read_cells(running), already_running=True)

    prepare(env, database(ws))
    out_dir(ws).mkdir(parents=True, exist_ok=True)
    log = log_path(ws)
    argv = [sys.executable, "-m", "hermetic.nb.lifecycle", "serve", str(repo.root), ws, str(log)]
    with log.open("wb") as handle:
        proc = subprocess.Popen(
            argv,
            cwd=repo.root,
            env=kernel_env(env, ws),
            stdin=subprocess.DEVNULL,
            stdout=handle,
            stderr=subprocess.STDOUT,
            start_new_session=True,  # survives the shell (and the agent's command) that ran it
        )
    threading.Thread(target=proc.wait, daemon=True).start()  # reap it if it ends while we live

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        found = lock.read(workspace)
        if found is not None and found.pid == proc.pid:
            return found, summarize(kernel.read_cells(found), already_running=False)
        if proc.poll() is not None:
            raise HermeticError(f"the notebook did not start: {background_error(log)}")
        time.sleep(0.5)
    with contextlib.suppress(ProcessLookupError):
        os.kill(proc.pid, signal.SIGTERM)  # it stops marimo on its way out
    raise HermeticError(f"the notebook did not start within {int(timeout)}s: see {log}")


def background_error(log: Path) -> str:
    """The background process's own error line, or a pointer to the log."""
    try:
        lines = log.read_text(errors="replace").splitlines()
    except OSError:
        lines = []
    for line in reversed(lines):
        if line.startswith(ERROR_PREFIX):
            return f"{line[len(ERROR_PREFIX) :]} (log: {log})"
    return f"see {log}"


# --- stop and open -------------------------------------------------------------------------


def stop(cwd: Path, ws: str, timeout: float = STOP_TIMEOUT_S) -> int:
    """Stop the kernel of <ID> started in this checkout; the number of cells saved."""
    ws = workspace_id(ws)
    repo = Repo.find(cwd)
    workspace = repo.workspace(ws)
    running = lock.require(workspace, ws)
    with contextlib.suppress(ProcessLookupError):
        os.kill(running.pid, signal.SIGTERM)
    deadline = time.monotonic() + timeout
    while lock.alive(running.pid) and time.monotonic() < deadline:
        time.sleep(0.2)
    if lock.alive(running.pid):
        raise HermeticError(
            f"the notebook's process (pid {running.pid}) did not stop: kill -9 {running.pid}"
        )
    lock.remove(workspace, running.pid)  # normally already removed by the process itself
    return cell_count(Path(running.notebook))


def open_url(cwd: Path, ws: str) -> str:
    """The URL (with its access token) of the kernel of <ID> started in this checkout."""
    ws = workspace_id(ws)
    return lock.require(Repo.find(cwd).workspace(ws), ws).url


# --- talking to marimo ---------------------------------------------------------------------


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def ws_url(url: str) -> str:
    """The websocket URL of the marimo session endpoint for a server URL with access_token."""
    parts = urlsplit(url)
    token = parse_qs(parts.query)["access_token"][0]
    session = "s_" + secrets.token_hex(3)
    return f"ws://{parts.netloc}/ws?session_id={session}&access_token={token}"


def ws_attach(url: str, timeout: float = 120, connect_within: float = 30) -> None:
    """Connect once to the marimo server so it creates the notebook session, then disconnect.

    Uses marimo's internal `/ws` endpoint (pinned marimo version). Waits for the `ready`
    event; the session survives the disconnect. marimo can print its URL a moment before it
    accepts connections, so a refused connection is retried for `connect_within` seconds.
    """

    async def attach() -> None:
        async with websockets.connect(ws_url(url), max_size=None) as conn:
            async with asyncio.timeout(timeout):
                async for message in conn:
                    if isinstance(message, str) and '"event":"ready"' in message.replace(" ", ""):
                        return

    deadline = time.monotonic() + connect_within
    while True:
        try:
            asyncio.run(attach())
            return
        except TimeoutError as exc:
            raise HermeticError("marimo did not finish creating the notebook session") from exc
        except OSError as exc:
            if time.monotonic() >= deadline:
                raise HermeticError(f"cannot attach to the marimo server: {exc}") from exc
            time.sleep(0.5)
        except websockets.WebSocketException as exc:
            raise HermeticError(f"cannot attach to the marimo server: {exc}") from exc


def notebook_id(listing: str, notebook: Path) -> str | None:
    """The notebook's ID in `marimo pair list --url` JSON output, matched by path."""
    entries = json.loads(listing or "{}").get("notebooks", [])
    for entry in entries:
        found = entry.get("notebook_id") or entry.get("id")
        path = entry.get("path")
        if found and (path is None or Path(path).resolve() == notebook.resolve()):
            return found
    return None


def find_notebook_id(url: str, notebook: Path, cwd: Path, tries: int = 30) -> str:
    for _ in range(tries):
        listing = subprocess.run(
            [*MARIMO, "pair", "list", "--url", url], cwd=cwd, capture_output=True, text=True
        )
        if listing.returncode == 0:
            with contextlib.suppress(ValueError):
                found = notebook_id(listing.stdout, notebook)
                if found:
                    return found
        time.sleep(1)
    raise HermeticError("the notebook does not appear in `marimo pair list`")


def wait_for_url(proc: subprocess.Popen, log: Path) -> str:
    deadline = time.monotonic() + STARTUP_TIMEOUT_S
    while time.monotonic() < deadline:
        match = URL.search(log.read_text(errors="replace"))
        if match:
            return match.group(0)
        if proc.poll() is not None:
            raise HermeticError(f"marimo exited with code {proc.returncode}")
        time.sleep(0.5)
    raise HermeticError(f"marimo did not print its URL within {STARTUP_TIMEOUT_S}s")


def stop_group(proc: subprocess.Popen) -> None:
    """Stop marimo and its children (uvx -> marimo -> uv run -> kernel): its process group."""

    def signal_group(sig: int) -> None:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, sig)

    signal_group(signal.SIGTERM)
    try:
        proc.wait(10)
    except subprocess.TimeoutExpired:
        signal_group(signal.SIGKILL)
        proc.wait()


# --- the background process ----------------------------------------------------------------


def _interrupt(signum: int, frame: object) -> None:
    raise KeyboardInterrupt


def serve(root: Path, ws: str, log: Path) -> None:
    """The background process: own the kernel until SIGTERM (or until marimo exits).

    Runs with the kernel's environment (`kernel_env`) and its stdout/stderr in the log.
    """
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, _interrupt)
    repo = Repo(root)
    workspace = repo.workspace(ws)
    notebook = repo.notebook(ws)
    port = free_port()
    argv = [*MARIMO, "edit", "--sandbox", "--headless", "--port", str(port),
            repo.relative(notebook)]  # fmt: skip
    proc = None
    try:
        sys.stdout.flush()
        try:
            proc = subprocess.Popen(
                argv,
                cwd=root,
                stdin=subprocess.DEVNULL,
                stdout=sys.stdout,  # the log
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        except FileNotFoundError as exc:
            raise HermeticError("uvx was not found on PATH: install uv") from exc
        url = wait_for_url(proc, log)
        ws_attach(url)
        found = lock.Lock(
            question=ws,
            url=url,
            notebook_id=find_notebook_id(url, notebook, root),
            pid=os.getpid(),
            port=port,
            notebook=str(notebook),
            checkout=str(root),
            out=os.environ.get("HERMETIC_OUT", str(out_dir(ws))),
            started_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            hermetic_version=__version__,
        )
        kernel.execute(found, RUN_ALL, timeout=RUN_ALL_TIMEOUT_S)  # failing cells are fine
        lock.write(workspace, found)
        print("hermetic: ready", flush=True)
        proc.wait()
        print(f"{ERROR_PREFIX}marimo exited with code {proc.returncode}", flush=True)
    except KeyboardInterrupt:
        pass
    except HermeticError as exc:
        print(f"{ERROR_PREFIX}{exc}", flush=True)
        raise SystemExit(1) from None
    finally:
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(sig, signal.SIG_IGN)  # a second signal must not orphan marimo
        lock.remove(workspace, os.getpid())
        if proc is not None:
            stop_group(proc)


def main(argv: list[str]) -> None:
    if len(argv) != 4 or argv[0] != "serve":
        raise SystemExit("usage: python -m hermetic.nb.lifecycle serve <checkout> <ID> <log>")
    serve(Path(argv[1]), workspace_id(argv[2]), Path(argv[3]))


if __name__ == "__main__":
    main(sys.argv[1:])

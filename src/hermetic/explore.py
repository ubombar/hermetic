"""`hermetic explore`: a live, headless marimo session for the agent (SPEC 3.4)."""

import asyncio
import contextlib
import json
import os
import re
import secrets
import signal
import socket
import subprocess
import tempfile
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import websockets

from hermetic import MARIMO, clickhouse, git
from hermetic.errors import HermeticError
from hermetic.repo import Repo, workspace_id

URL = re.compile(r"https?://\S+access_token=[\w-]+")
STARTUP_TIMEOUT_S = 300  # first start builds the sandbox environment


def explore_out(ws: str) -> Path:
    return Path(tempfile.gettempdir()) / "hermetic" / ws / "explore"


def server_file(ws: str) -> Path:
    """Where a running `hermetic explore` records its server, for `hermetic open`."""
    return explore_out(ws).parent / "server.json"


def write_server(ws: str, record: dict) -> None:
    path = server_file(ws)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    tmp.chmod(0o600)  # holds the access token
    tmp.replace(path)


def read_server(ws: str) -> dict | None:
    try:
        return json.loads(server_file(ws).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def alive(pid: int) -> bool:
    if pid <= 0:  # os.kill(0, ...) would signal our own process group
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def running(ws: str) -> dict | None:
    """The record of a live `hermetic explore <ID>` server, of any repository."""
    record = read_server(ws)
    if record is None or not alive(int(record.get("pid", 0))):
        return None
    return record


def own_server(cwd: Path, ws: str) -> dict | None:
    """The live explore server of <ID> if it belongs to this repository."""
    record = running(ws)
    if record is None or Path(record["git_common_dir"]) != git.common_dir(cwd):
        return None
    return record


def cell_count(notebook: Path) -> int:
    return sum(1 for line in notebook.read_text(encoding="utf-8").splitlines()
               if line.startswith("@app.cell"))  # fmt: skip


def stop_server(cwd: Path, ws: str, timeout: float = 30) -> tuple[int, Path]:
    """Stop this repository's explore server of <ID>; the cells saved and the notebook path."""
    ws = workspace_id(ws)
    record = own_server(cwd, ws)
    if record is None:
        raise HermeticError(f"no explore server is running for {ws} in this repository")
    pid = int(record["pid"])
    with contextlib.suppress(ProcessLookupError):
        os.kill(pid, signal.SIGTERM)  # explore stops marimo's process group and exits
    deadline = time.monotonic() + timeout
    while alive(pid) and time.monotonic() < deadline:
        time.sleep(0.2)
    if alive(pid):
        raise HermeticError(f"the explore server (pid {pid}) did not stop: kill -9 {pid}")
    notebook = Path(record["notebook"])
    return cell_count(notebook), notebook


def remove_server(ws: str, pid: int) -> None:
    """Remove the record, unless another explore has replaced it since."""
    record = read_server(ws)
    if record is not None and record.get("pid") == pid:
        server_file(ws).unlink(missing_ok=True)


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


def ws_attach(url: str, timeout: float = 120) -> None:
    """Connect once to the marimo server so it creates the notebook session, then disconnect.

    Uses marimo's internal `/ws` endpoint (pinned marimo version). Waits for the `ready`
    event; the session survives the disconnect.
    """

    async def attach() -> None:
        async with websockets.connect(ws_url(url), max_size=None) as conn:
            async with asyncio.timeout(timeout):
                async for message in conn:
                    if isinstance(message, str) and '"event":"ready"' in message.replace(" ", ""):
                        return

    try:
        asyncio.run(attach())
    except TimeoutError as exc:
        raise HermeticError("marimo did not finish creating the notebook session") from exc
    except (OSError, websockets.WebSocketException) as exc:
        raise HermeticError(f"cannot attach to the marimo server: {exc}") from exc


def notebook_id(listing: str, notebook: Path, port: int) -> str | None:
    """Find the notebook in `marimo pair list` JSON output by path and port."""
    for entry in json.loads(listing).get("notebooks", []):
        same_path = Path(entry.get("path", "")).resolve() == notebook.resolve()
        if same_path and urlsplit(entry.get("url", "")).port == port:
            return entry["id"]
    return None


def _wait_for_url(proc: subprocess.Popen, log: Path) -> str:
    deadline = time.monotonic() + STARTUP_TIMEOUT_S
    while time.monotonic() < deadline:
        match = URL.search(log.read_text(errors="replace"))
        if match:
            return match.group(0)
        if proc.poll() is not None:
            raise HermeticError(f"marimo exited with code {proc.returncode}: see {log}")
        time.sleep(0.5)
    raise HermeticError(f"marimo did not print its URL within {STARTUP_TIMEOUT_S}s: see {log}")


def _find_notebook_id(cwd: Path, env: Mapping[str, str], notebook: Path, port: int) -> str:
    for _ in range(20):
        listing = subprocess.run(
            [*MARIMO, "pair", "list"], cwd=cwd, env=env, capture_output=True, text=True
        )
        if listing.returncode == 0:
            found = notebook_id(listing.stdout, notebook, port)
            if found:
                return found
        time.sleep(1)
    raise HermeticError("the notebook does not appear in `marimo pair list`")


def stop(proc: subprocess.Popen) -> None:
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


def _interrupt(signum: int, frame: object) -> None:
    raise KeyboardInterrupt


def _stop_on_signals() -> None:
    """Ctrl-C, `kill` and a closed terminal all stop the server.

    SIGINT is set explicitly because a backgrounded process may have inherited it as ignored.
    """
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, _interrupt)


def explore(cwd: Path, ws: str, env: Mapping[str, str], echo: Callable[[str], None]) -> None:
    ws = workspace_id(ws)
    repo = Repo.find(cwd)
    notebook = repo.require_notebook(ws)

    database = f"scratch_{ws.lower()}"
    client = clickhouse.Connection.from_env(env).client()
    clickhouse.check_query_log(client)  # `hermetic run` needs it: say so before work starts
    clickhouse.create_database(client, database, if_not_exists=True)

    out = explore_out(ws)
    out.mkdir(parents=True, exist_ok=True)
    run_env = {
        **env,
        "HERMETIC_QUESTION": ws,
        "HERMETIC_RUN": "explore",
        "HERMETIC_DB": database,
        "HERMETIC_OUT": str(out),
    }
    port = free_port()
    log = out.parent / "marimo.log"
    argv = [
        *MARIMO,
        "edit",
        "--sandbox",
        "--headless",
        "--port",
        str(port),
        repo.relative(notebook),
    ]
    _stop_on_signals()
    with log.open("wb") as handle:
        try:
            proc = subprocess.Popen(
                argv,
                cwd=repo.root,
                env=run_env,
                stdout=handle,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
            )
        except FileNotFoundError as exc:
            raise HermeticError("uvx was not found on PATH: install uv") from exc
    try:
        url = _wait_for_url(proc, log)
        ws_attach(url)
        nb_id = _find_notebook_id(repo.root, run_env, notebook, port)
        write_server(
            ws,
            {
                "url": url,
                "notebook_id": nb_id,
                "pid": os.getpid(),
                "notebook": str(notebook),
                "git_common_dir": str(git.common_dir(repo.root)),
            },
        )
        echo(f"URL:        {url}")
        echo(f"Notebook:   {nb_id}")
        echo(f"Database:   {database}")
        echo(f"Artifacts:  {out}")
        echo(f"Server log: {log}")
        echo(f"Send code:  {' '.join(MARIMO)} pair execute --notebook {nb_id} --file -")
        echo(f"Saving:     every change is written to {repo.relative(notebook)} right away")
        echo("Stop:       hermetic explore --stop (or Ctrl-C)")
        echo("Ready.")
        proc.wait()
        if proc.returncode not in (0, None):
            raise HermeticError(f"marimo exited with code {proc.returncode}: see {log}")
    except KeyboardInterrupt:
        pass
    finally:
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(sig, signal.SIG_IGN)  # a second Ctrl-C must not orphan marimo
        remove_server(ws, os.getpid())
        stop(proc)

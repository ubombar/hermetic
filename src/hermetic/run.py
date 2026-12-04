"""`hermetic run`: the official, recorded run of a workspace's notebook (SPEC 3.5, 5)."""

import hashlib
import json
import os
import shutil
import socket
import stat
import subprocess
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from hermetic import MARIMO, MARIMO_VERSION, __version__, clickhouse, git
from hermetic.errors import HermeticError
from hermetic.repo import Repo, new_run_id, workspace_id


@dataclass(frozen=True)
class RunResult:
    ref: str
    commit: str
    status: str
    exit_code: int
    folder: Path


def _utc(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return "sha256:" + digest.hexdigest()


def hash_files(folder: Path) -> dict[str, str]:
    """sha256 of report.html and of every regular file under artifacts/ (symlinks skipped)."""
    files: dict[str, str] = {}
    report = folder / "report.html"
    if report.is_file() and not report.is_symlink():
        files["report.html"] = sha256(report)
    for path in sorted((folder / "artifacts").rglob("*")):
        if path.is_file() and not path.is_symlink():
            files[path.relative_to(folder).as_posix()] = sha256(path)
    return files


def make_read_only(folder: Path) -> None:
    """`chmod -R a-w`, without following symlinks; directories last."""
    for dirpath, dirnames, filenames in os.walk(folder, topdown=False):
        for name in filenames + dirnames:
            path = Path(dirpath) / name
            if not path.is_symlink():
                path.chmod(stat.S_IMODE(path.lstat().st_mode) & ~0o222)
    folder.chmod(stat.S_IMODE(folder.stat().st_mode) & ~0o222)


def tables_read(queries: list[dict[str, Any]], run_database: str) -> list[str]:
    """Tables the queries touched, minus the run database and `system` (DECISIONS 2026-12-04)."""
    names = {t for q in queries for t in q["tables"]}
    excluded = (f"{run_database}.", "system.")
    return sorted(t for t in names if not t.startswith(excluded))


def _new_run_folder(repo: Repo, ws: str) -> tuple[str, Path]:
    while True:
        run = new_run_id()
        folder = repo.run_dir(ws, run)
        if not folder.exists():
            (folder / "artifacts").mkdir(parents=True)
            return run, folder


def run(cwd: Path, ws: str, force: bool, env: Mapping[str, str]) -> RunResult:
    ws = workspace_id(ws)
    repo = Repo.find(cwd)
    notebook = repo.require_notebook(ws)

    dirty = git.dirty_paths(repo.root)
    if dirty and not force:
        raise HermeticError(
            f"the working tree has {len(dirty)} uncommitted change(s): commit first, or use --force"
        )
    commit = git.head(repo.root)
    question_commit = git.last_commit(repo.root, repo.relative(repo.workspace(ws)))

    connection = clickhouse.Connection.from_env(env)
    client = connection.client()

    run_id, folder = _new_run_folder(repo, ws)
    ref = f"{ws}/{run_id}"
    database = f"run_{ws.lower()}_{run_id}"
    clickhouse.create_database(client, database)
    shutil.rmtree(notebook.parent / "__marimo__", ignore_errors=True)

    run_env = {
        **env,
        "HERMETIC_QUESTION": ws,
        "HERMETIC_RUN": run_id,
        "HERMETIC_DB": database,
        "HERMETIC_OUT": str((folder / "artifacts").resolve()),
    }
    argv = [
        *MARIMO,
        "export",
        "html",
        "--sandbox",
        repo.relative(notebook),
        "-o",
        repo.relative(folder / "report.html"),
    ]
    started = datetime.now(UTC)
    clock = time.monotonic()
    with (folder / "export.log").open("wb") as log:
        try:
            exit_code = subprocess.run(
                argv, cwd=repo.root, env=run_env, stdout=log, stderr=subprocess.STDOUT
            ).returncode
        except FileNotFoundError:
            log.write(b"hermetic: uvx was not found on PATH\n")
            exit_code = 127
    duration = time.monotonic() - clock
    finished = datetime.now(UTC)

    clickhouse.flush_logs(client)
    queries = clickhouse.query_log(client, ref, started)
    record = {
        "hermetic_version": __version__,
        "marimo_version": MARIMO_VERSION,
        "question": ws,
        "run": run_id,
        "ref": ref,
        "status": "success" if exit_code == 0 else "failed",
        "exit_code": exit_code,
        "started_at": _utc(started),
        "finished_at": _utc(finished),
        "duration_s": round(duration, 1),
        "host": socket.gethostname(),
        "commit": commit,
        "question_commit": question_commit,
        "forced": bool(dirty) and force,
        "dirty_paths": dirty,
        "clickhouse": connection.record(database),
        "tables_read": tables_read(queries, database),
        "tables_created": clickhouse.tables_with_rows(client, database),
        "queries": [{k: v for k, v in q.items() if k != "tables"} for q in queries],
        "files": hash_files(folder),
    }
    (folder / "run.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    make_read_only(folder)
    return RunResult(ref, commit, record["status"], exit_code, folder)

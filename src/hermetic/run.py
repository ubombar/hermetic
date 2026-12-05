"""`hermetic run`: the official, recorded run of a workspace's notebook (SPEC 3.5, 5)."""

import hashlib
import json
import os
import shutil
import socket
import stat
import subprocess
import time
import traceback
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
    exit_code: int | None
    folder: Path
    failed_stage: str | None
    error: str | None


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


def read_summary(folder: Path) -> dict[str, Any] | None:
    """`artifacts/summary.json` if it is a JSON object, else None (SPEC 5)."""
    path = folder / "artifacts" / "summary.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _write(folder: Path, record: dict[str, Any]) -> None:
    (folder / "run.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")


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
    clickhouse.check_query_log(client)  # before the run folder exists: nothing is left behind

    run_id, folder = _new_run_folder(repo, ws)
    ref = f"{ws}/{run_id}"
    database = f"run_{ws.lower()}_{run_id}"
    started = datetime.now(UTC)
    record: dict[str, Any] = {
        "hermetic_version": __version__,
        "marimo_version": MARIMO_VERSION,
        "question": ws,
        "run": run_id,
        "ref": ref,
        "status": "running",
        "failed_stage": None,
        "error": None,
        "exit_code": None,
        "started_at": _utc(started),
        "finished_at": None,
        "duration_s": None,
        "host": socket.gethostname(),
        "commit": commit,
        "question_commit": question_commit,
        "forced": bool(dirty) and force,
        "dirty_paths": dirty,
        "clickhouse": connection.record(database),
        "tables_read": [],
        "tables_created": [],
        "queries": [],
        "summary": None,
        "files": {},
    }
    _write(folder, record)  # a run killed half-way still says so
    log = (folder / "run.log").open("w", encoding="utf-8")
    clock = time.monotonic()
    stage = "creating the run database"
    interrupted: BaseException | None = None
    try:
        log.write(f"{_utc(datetime.now(UTC))} {stage}: {database}\n")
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
        stage = "running the notebook"
        log.write(f"{_utc(datetime.now(UTC))} {stage}: {' '.join(argv)}\n")
        log.flush()
        with (folder / "export.log").open("wb") as export_log:
            try:
                exit_code = subprocess.run(
                    argv, cwd=repo.root, env=run_env, stdout=export_log, stderr=subprocess.STDOUT
                ).returncode
            except FileNotFoundError:
                export_log.write(b"hermetic: uvx was not found on PATH\n")
                exit_code = 127
        record["exit_code"] = exit_code
        if exit_code != 0:
            record["failed_stage"] = stage
            record["error"] = f"the notebook exited with code {exit_code}: see export.log"
        stage = "reading the query log"
        log.write(f"{_utc(datetime.now(UTC))} {stage}\n")
        clickhouse.flush_logs(client)
        queries = clickhouse.query_log(client, ref, started, datetime.now(UTC))
        record["tables_read"] = tables_read(queries, database)
        record["queries"] = [{k: v for k, v in q.items() if k != "tables"} for q in queries]
        stage = "counting the created tables"
        log.write(f"{_utc(datetime.now(UTC))} {stage}\n")
        record["tables_created"] = clickhouse.tables_with_rows(client, database)
        record["status"] = "success" if exit_code == 0 else "failed"
    except BaseException as exc:  # anything once the run folder exists is recorded in it
        record["status"] = "failed"
        record["failed_stage"] = stage
        record["error"] = (str(exc).strip().splitlines() or [type(exc).__name__])[0]
        log.write(f"{_utc(datetime.now(UTC))} failed while {stage}:\n{traceback.format_exc()}")
        if not isinstance(exc, Exception):
            interrupted = exc
    finished = datetime.now(UTC)
    log.write(f"{_utc(finished)} {record['status']}\n")
    log.close()
    record["finished_at"] = _utc(finished)
    record["duration_s"] = round(time.monotonic() - clock, 1)
    record["summary"] = read_summary(folder)
    record["files"] = hash_files(folder)
    _write(folder, record)
    make_read_only(folder)
    if interrupted is not None:
        raise interrupted
    return RunResult(
        ref,
        commit,
        record["status"],
        record["exit_code"],
        folder,
        record["failed_stage"],
        record["error"],
    )

"""`hermetic doctor`: check everything an agent needs, before starting one (SPEC 3.10)."""

import shutil
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from hermetic import MARIMO, MARIMO_VERSION, clickhouse
from hermetic.errors import HermeticError
from hermetic.repo import Repo

PROBE_DATABASE = "hermetic_doctor"


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool | None  # None: skipped because an earlier check failed
    detail: str


def _first_line(exc: BaseException) -> str:
    text = str(exc).strip()
    return text.splitlines()[0] if text else type(exc).__name__


def marimo_version() -> str:
    """The version `uvx marimo@<pinned>` reports (fetches marimo the first time)."""
    result = subprocess.run(
        [*MARIMO, "--version"], capture_output=True, text=True, timeout=600, check=False
    )
    if result.returncode != 0:
        lines = (result.stderr or result.stdout).strip().splitlines()
        raise HermeticError(lines[-1] if lines else f"exit code {result.returncode}")
    return result.stdout.strip()


def _repo(cwd: Path) -> Check:
    try:
        repo = Repo.find(cwd)
    except HermeticError as exc:
        return Check("repository", False, str(exc))
    if not repo.hermetic.is_dir():
        return Check("repository", False, "not initialised: run `hermetic init`")
    return Check("repository", True, str(repo.root))


def _tools(version: Callable[[], str], env: Mapping[str, str]) -> list[Check]:
    checks = []
    if shutil.which("uvx", path=env.get("PATH")) is None:
        checks.append(Check("uv", False, "uvx is not on PATH: install uv"))
        checks.append(Check("marimo", None, "needs uv"))
    else:
        checks.append(Check("uv", True, "uvx found"))
        try:
            got = version()
            ok = MARIMO_VERSION in got
            checks.append(
                Check("marimo", ok, got if ok else f"expected {MARIMO_VERSION}, got {got}")
            )
        except (HermeticError, OSError, subprocess.TimeoutExpired) as exc:
            checks.append(Check("marimo", False, f"uvx marimo failed: {_first_line(exc)}"))
    found = shutil.which("claude", path=env.get("PATH")) is not None
    checks.append(Check("claude", found, "found" if found else "not on PATH: install Claude Code"))
    return checks


def _clickhouse(env: Mapping[str, str]) -> list[Check]:
    names = ["query log flush", "query log read", "database write"]
    try:
        connection = clickhouse.Connection.from_env(env)
        client = connection.client()
        client.command("SELECT 1")
    except Exception as exc:  # missing variables, refused, authentication
        detail = str(exc) if isinstance(exc, HermeticError) else _first_line(exc)
        return [Check("clickhouse", False, detail)] + [
            Check(n, None, "needs ClickHouse") for n in names
        ]
    checks = [Check("clickhouse", True, f"{connection.user}@{connection.host}:{connection.port}")]
    try:
        clickhouse.flush_logs(client)
        checks.append(Check("query log flush", True, "SYSTEM FLUSH LOGS allowed"))
    except HermeticError as exc:
        checks.append(Check("query log flush", False, str(exc)))
    try:
        client.query("SELECT 1 FROM system.query_log LIMIT 1")
        checks.append(Check("query log read", True, "system.query_log readable"))
    except Exception as exc:
        checks.append(
            Check("query log read", False, f"cannot read system.query_log: {_first_line(exc)}")
        )
    table = f"{clickhouse.quote(PROBE_DATABASE)}.probe"
    try:
        clickhouse.create_database(client, PROBE_DATABASE, if_not_exists=True)
        clickhouse.command(client, f"CREATE OR REPLACE TABLE {table} (x UInt8) ENGINE = Memory")
        clickhouse.command(client, f"INSERT INTO {table} VALUES (1)")
        rows = int(client.command(f"SELECT count() FROM {table}"))
        clickhouse.command(client, f"DROP TABLE {table}")
        checks.append(Check("database write", rows == 1, f"created, wrote and read {table}"))
    except Exception as exc:
        checks.append(Check("database write", False, _first_line(exc)))
    return checks


def doctor(
    cwd: Path, env: Mapping[str, str], version: Callable[[], str] = marimo_version
) -> list[Check]:
    """Every check, in order; none stops the others (dependent ones are skipped)."""
    return [_repo(cwd), *_tools(version, env), *_clickhouse(env)]

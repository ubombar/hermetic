"""hermetic's own ClickHouse calls, configured by the HERMETIC_CLICKHOUSE_* variables."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import clickhouse_connect
from clickhouse_connect.driver.client import Client
from clickhouse_connect.driver.exceptions import ClickHouseError

from hermetic.errors import HermeticError


@dataclass(frozen=True)
class Connection:
    host: str
    port: int
    user: str
    password: str

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "Connection":
        user = env.get("HERMETIC_CLICKHOUSE_USER")
        if not user:
            raise HermeticError(
                "HERMETIC_CLICKHOUSE_USER is not set: export the HERMETIC_CLICKHOUSE_* variables "
                "in your shell"
            )
        port = env.get("HERMETIC_CLICKHOUSE_PORT", "8123")
        if not port.isdigit():
            raise HermeticError(f"HERMETIC_CLICKHOUSE_PORT={port!r} is not a port number")
        return cls(
            host=env.get("HERMETIC_CLICKHOUSE_HOST", "localhost"),
            port=int(port),
            user=user,
            password=env.get("HERMETIC_CLICKHOUSE_PASSWORD", ""),
        )

    def record(self, database: str) -> dict[str, Any]:
        """The connection as written to run.json (never the password)."""
        return {"host": self.host, "port": self.port, "user": self.user, "database": database}

    def client(self) -> Client:
        try:
            return clickhouse_connect.get_client(
                host=self.host, port=self.port, username=self.user, password=self.password
            )
        except Exception as exc:  # connection refused, auth failure, ...
            raise HermeticError(
                f"cannot connect to ClickHouse at {self.host}:{self.port} as {self.user}: "
                f"{_first_line(exc)}; check the HERMETIC_CLICKHOUSE_* variables"
            ) from exc


def _first_line(exc: BaseException) -> str:
    text = str(exc).strip()
    return text.splitlines()[0] if text else type(exc).__name__


def quote(name: str) -> str:
    return "`" + name.replace("\\", "\\\\").replace("`", "\\`") + "`"


def command(client: Client, sql: str) -> None:
    try:
        client.command(sql)
    except ClickHouseError as exc:
        raise HermeticError(f"ClickHouse refused `{sql}`: {_first_line(exc)}") from exc


def create_database(client: Client, name: str, if_not_exists: bool = False) -> None:
    clause = "IF NOT EXISTS " if if_not_exists else ""
    command(client, f"CREATE DATABASE {clause}{quote(name)}")


def flush_logs(client: Client) -> None:
    command(client, "SYSTEM FLUSH LOGS")


def check_query_log(client: Client) -> None:
    """Fail unless SYSTEM FLUSH LOGS is allowed and system.query_log is readable (SPEC 3.5)."""
    flush_logs(client)
    try:
        client.query("SELECT 1 FROM system.query_log LIMIT 1")
    except ClickHouseError as exc:
        raise HermeticError(
            f"cannot read system.query_log ({_first_line(exc)}): hermetic records every run "
            "from it, so enable query logging on the server and grant SELECT on it"
        ) from exc


def _iso(micros: int) -> str:
    return datetime.fromtimestamp(micros / 1_000_000, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def query_log(
    client: Client, log_comment: str, since: datetime, until: datetime
) -> list[dict[str, Any]]:
    """Rows of system.query_log tagged with `log_comment`, oldest first.

    A finished or failed query also has a QueryStart row; that row is dropped so each query
    appears once. A QueryStart row with no later row (a query that never ended) is kept.
    """
    result = client.query(
        """
        SELECT query_id, query, toString(type) AS type,
               toUnixTimestamp64Micro(query_start_time_microseconds) AS start_us,
               query_duration_ms, read_rows, exception, tables
        FROM system.query_log
        WHERE log_comment = {comment:String}
          AND event_date >= toDate(toDateTime({since:UInt32})) - 1
          AND event_time >= toDateTime({since:UInt32}) - 60
          AND event_time <= toDateTime({until:UInt32}) + 60
        ORDER BY event_time_microseconds, type
        """,
        parameters={
            "comment": log_comment,
            "since": int(since.timestamp()),
            "until": int(until.timestamp()),
        },
    )
    rows = [dict(zip(result.column_names, row, strict=True)) for row in result.result_rows]
    ended = {r["query_id"] for r in rows if r["type"] != "QueryStart"}
    return [
        {
            "query": r["query"],
            "type": r["type"],
            "event_time": _iso(r["start_us"]),
            "duration_ms": r["query_duration_ms"],
            "read_rows": r["read_rows"],
            "exception": r["exception"] or None,
            "tables": list(r["tables"]),
        }
        for r in rows
        if not (r["type"] == "QueryStart" and r["query_id"] in ended)
    ]


def tables_with_rows(client: Client, database: str) -> list[dict[str, Any]]:
    names = client.query(
        "SELECT name FROM system.tables WHERE database = {db:String} ORDER BY name",
        parameters={"db": database},
    ).result_rows
    tables = []
    for (name,) in names:
        try:
            rows = client.command(f"SELECT count() FROM {quote(database)}.{quote(name)}")
            rows = int(rows)
        except ClickHouseError:
            rows = None
        tables.append({"name": f"{database}.{name}", "rows": rows})
    return tables


def database_exists(client: Client, name: str) -> bool:
    return bool(
        client.command(
            "SELECT count() FROM system.databases WHERE name = {db:String}",
            parameters={"db": name},
        )
    )

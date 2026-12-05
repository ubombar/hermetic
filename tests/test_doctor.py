"""SPEC 3.10: `hermetic doctor`, against a fake ClickHouse client (no server needed)."""

import os
from pathlib import Path

import pytest
from clickhouse_connect.driver.exceptions import DatabaseError

from hermetic import doctor as doctor_mod
from hermetic.doctor import doctor


class FakeClient:
    def __init__(self, query_log: bool = True):
        self.query_log = query_log
        self.commands: list[str] = []

    def command(self, sql: str):
        self.commands.append(sql)
        return 1 if sql.startswith("SELECT count()") else None

    def query(self, sql: str):
        if not self.query_log:
            raise DatabaseError("Code: 60. Unknown table expression identifier 'system.query_log'")


class FakeConnection:
    user, host, port = "me", "localhost", 8123

    def __init__(self, client: FakeClient):
        self._client = client

    def client(self) -> FakeClient:
        return self._client


def fake_clickhouse(monkeypatch: pytest.MonkeyPatch, client: FakeClient) -> None:
    monkeypatch.setattr(
        doctor_mod.clickhouse.Connection,
        "from_env",
        classmethod(lambda cls, env: FakeConnection(client)),
    )


def by_name(checks) -> dict:
    return {c.name: (c.ok, c.detail) for c in checks}


def test_doctor_all_ok(initialised: Path, monkeypatch: pytest.MonkeyPatch):
    client = FakeClient()
    fake_clickhouse(monkeypatch, client)
    checks = by_name(doctor(initialised, {"PATH": os.environ["PATH"]}, version=lambda: "0.26.1"))
    assert checks["repository"] == (True, str(initialised))
    assert checks["marimo"] == (True, "0.26.1")
    for name in ("clickhouse", "query log flush", "query log read", "database write"):
        assert checks[name][0] is True, name
    assert "SYSTEM FLUSH LOGS" in client.commands
    assert client.commands[-1] == "DROP TABLE `hermetic_doctor`.probe"


def test_doctor_reports_every_problem(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    fake_clickhouse(monkeypatch, FakeClient(query_log=False))
    checks = by_name(doctor(tmp_path, {"PATH": os.environ["PATH"]}, version=lambda: "0.25.0"))
    assert checks["repository"][0] is False
    assert checks["marimo"] == (False, "expected 0.26.1, got 0.25.0")
    assert checks["query log read"][0] is False and "Unknown table" in checks["query log read"][1]
    assert checks["database write"][0] is True  # the other checks still ran


def test_doctor_without_clickhouse_settings_skips_dependent_checks(initialised: Path):
    checks = by_name(doctor(initialised, {"PATH": os.environ["PATH"]}, version=lambda: "0.26.1"))
    assert (
        checks["clickhouse"][0] is False and "HERMETIC_CLICKHOUSE_USER" in checks["clickhouse"][1]
    )
    assert checks["query log read"] == (None, "needs ClickHouse")

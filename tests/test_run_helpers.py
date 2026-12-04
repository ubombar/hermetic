"""SPEC 3.5 helpers that need no ClickHouse."""

import hashlib
import os
from pathlib import Path

import pytest

from hermetic.clickhouse import Connection
from hermetic.errors import HermeticError
from hermetic.run import hash_files, make_read_only, tables_read


def test_hash_files_covers_report_and_artifacts_only(tmp_path: Path):
    (tmp_path / "artifacts" / "sub").mkdir(parents=True)
    (tmp_path / "report.html").write_text("<html>")
    (tmp_path / "export.log").write_text("log")
    (tmp_path / "artifacts" / "sub" / "a.csv").write_text("a,b\n")
    files = hash_files(tmp_path)
    assert set(files) == {"report.html", "artifacts/sub/a.csv"}
    assert files["report.html"] == "sha256:" + hashlib.sha256(b"<html>").hexdigest()


def test_make_read_only(tmp_path: Path):
    (tmp_path / "run" / "artifacts").mkdir(parents=True)
    (tmp_path / "run" / "artifacts" / "x").write_text("x")
    make_read_only(tmp_path / "run")
    for path in [tmp_path / "run", *(tmp_path / "run").rglob("*")]:
        assert not os.stat(path).st_mode & 0o222
    for path in [tmp_path / "run", tmp_path / "run" / "artifacts"]:
        path.chmod(0o755)  # let pytest clean up


def test_tables_read_excludes_run_database_and_system():
    queries = [
        {"tables": ["src.x", "run_q0001_rabcde.t"]},
        {"tables": ["src.x", "retina.paths", "system.one"]},
    ]
    assert tables_read(queries, "run_q0001_rabcde") == ["retina.paths", "src.x"]


def test_connection_from_env():
    with pytest.raises(HermeticError, match="HERMETIC_CLICKHOUSE_USER"):
        Connection.from_env({})
    c = Connection.from_env({"HERMETIC_CLICKHOUSE_USER": "u"})
    assert (c.host, c.port, c.password) == ("localhost", 8123, "")
    assert c.record("db") == {"host": "localhost", "port": 8123, "user": "u", "database": "db"}

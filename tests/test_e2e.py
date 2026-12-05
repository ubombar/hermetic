"""End-to-end Definition of Done (SPEC §9, items 1-8): real git, uv, marimo and ClickHouse.

Skipped unless HERMETIC_CLICKHOUSE_USER is set; see docs/DEVELOPMENT.md for a docker command.
"""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import commit_all, sh

from hermetic import templates
from hermetic.clickhouse import Connection

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(
        not os.environ.get("HERMETIC_CLICKHOUSE_USER"),
        reason="needs ClickHouse: set HERMETIC_CLICKHOUSE_* (see docs/DEVELOPMENT.md)",
    ),
]

TEST_CELLS = """
@app.cell
def _(client):
    client.command(
        "CREATE OR REPLACE TABLE t ENGINE = MergeTree ORDER BY n AS "
        "SELECT number AS n, number % 7 AS k FROM src.x WHERE number % 2 = 0"
    )
    summary = client.query_df("SELECT k, count() AS c FROM t GROUP BY k ORDER BY k")
    return (summary,)


@app.cell
def _(OUT, summary):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    summary.to_csv(OUT / "summary.csv", index=False)
    _fig, _ax = plt.subplots()
    _ax.bar(summary["k"], summary["c"])
    _fig.savefig(OUT / "plot.png")
    return
"""

FAILING_CELL = """
@app.cell
def _(client):
    client.command("SELECT * FROM src.does_not_exist")
"""


def test_notebook(ws: str, cells: str) -> str:
    source = templates.notebook(ws).replace('"pandas",', '"pandas",\n#     "matplotlib",')
    marker = '\nif __name__ == "__main__":'
    return source.replace(marker, cells + "\n" + marker)


test_notebook.__test__ = False  # a helper, not a test


def hermetic(cwd: Path, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "hermetic", *args],
        cwd=cwd,
        input=stdin if stdin is not None else "",
        capture_output=True,
        text=True,
        timeout=900,
    )


def run_folder(repo: Path, result: subprocess.CompletedProcess) -> Path:
    ref = result.stdout.split("Run:")[1].split()[0]
    return repo / ".hermetic" / "runs" / ref


@pytest.fixture(scope="module")
def ch():
    client = Connection.from_env(os.environ).client()
    client.command("CREATE DATABASE IF NOT EXISTS src")
    client.command("CREATE OR REPLACE TABLE src.x (number UInt64) ENGINE = MergeTree ORDER BY ()")
    client.command("INSERT INTO src.x SELECT number FROM numbers(1000)")
    return client


def test_definition_of_done(git_repo: Path, ch):
    repo = git_repo

    # 1. init creates the layout and .gitignore lines; a second init fails.
    first = hermetic(repo, "init")
    assert first.returncode == 0, first.stderr
    assert "Initialised hermetic in" in first.stdout and "Next steps:" in first.stdout
    for path in ("workspaces/.gitkeep", "runs/.gitkeep", "CLAUDE.md.template"):
        assert (repo / ".hermetic" / path).is_file()
    ignored = (repo / ".gitignore").read_text().splitlines()
    assert ".claude/worktrees/" in ignored and "__marimo__/" in ignored
    second = hermetic(repo, "init")
    assert second.returncode != 0 and "already initialised" in second.stderr

    # 2. With a dirty tree, new fails.
    dirty = hermetic(repo, "new", "Test question", stdin="Count something.\n")
    assert dirty.returncode != 0 and "commit or stash" in dirty.stderr

    # 3. Unknown parent fails; new creates Q0001, commits it, renders question and parents.
    commit_all(repo, "hermetic init")
    unknown = hermetic(repo, "new", "x", "--parent", "Q0009", stdin="x\n")
    assert unknown.returncode != 0 and "Q0009" in unknown.stderr
    created = hermetic(repo, "new", "Test question", stdin="Count something.\n")
    assert created.returncode == 0, created.stderr
    assert created.stdout.strip() == "Q0001"
    claude_md = (repo / ".hermetic/workspaces/Q0001/CLAUDE.md").read_text()
    assert claude_md.endswith("# Question: Test question\n\nCount something.\n")
    assert sh(repo, "git", "status", "--porcelain") == ""
    assert "hermetic: new workspace Q0001" in sh(repo, "git", "log", "-1", "--format=%s")

    # 4. Parents render, comma-separated.
    empty = hermetic(repo, "new", "Second")
    assert empty.returncode != 0 and "content is empty" in empty.stderr
    second = hermetic(repo, "new", "Second", "--parent", "Q0001", stdin="c\n")
    assert second.stdout.strip() == "Q0002"
    q2 = (repo / ".hermetic/workspaces/Q0002/CLAUDE.md").read_text()
    assert "derived from the work on Q0001.\n" in q2
    third = hermetic(repo, "new", "Third", "--parent", "Q0001", "--parent", "Q0002", stdin="c\n")
    assert third.stdout.strip() == "Q0003"
    q3 = (repo / ".hermetic/workspaces/Q0003/CLAUDE.md").read_text()
    assert "derived from the work on Q0001 and Q0002.\n" in q3

    # 5. Replace Q0001's notebook with the test notebook; commit.
    notebook = repo / ".hermetic/workspaces/Q0001/notebook.py"
    notebook.write_text(test_notebook("Q0001", TEST_CELLS))
    commit_all(repo, "test notebook")
    question_commit = sh(repo, "git", "rev-parse", "HEAD").strip()
    (repo / "README.md").write_text("later commit, not touching the workspace\n")
    commit_all(repo, "unrelated")
    commit = sh(repo, "git", "rev-parse", "HEAD").strip()

    # 6. run succeeds and records everything.
    result = hermetic(repo, "run", "Q0001")
    assert result.returncode == 0, result.stdout + result.stderr
    folder = run_folder(repo, result)
    assert f"Commit: {commit}" in result.stdout and "Status: success" in result.stdout
    for name in (
        "report.html",
        "export.log",
        "run.log",
        "artifacts/summary.csv",
        "artifacts/plot.png",
    ):
        assert (folder / name).is_file(), name
    record = json.loads((folder / "run.json").read_text())
    run_id = folder.name
    database = f"run_q0001_{run_id}"
    assert record["ref"] == f"Q0001/{run_id}" and record["status"] == "success"
    assert record["commit"] == commit and record["question_commit"] == question_commit
    assert record["forced"] is False and record["dirty_paths"] == []
    assert record["clickhouse"]["database"] == database
    assert "password" not in record["clickhouse"]
    assert "src.x" in record["tables_read"]
    assert not any(t.startswith(database) for t in record["tables_read"])
    assert {"name": f"{database}.t", "rows": 500} in record["tables_created"]
    assert record["queries"]
    assert any("FROM src.x" in q["query"] for q in record["queries"])
    assert all(q["type"] != "QueryStart" for q in record["queries"])
    assert all(
        q["event_time"].endswith("Z") and len(q["event_time"]) == 20 for q in record["queries"]
    )
    assert set(record["files"]) == {"report.html", "artifacts/summary.csv", "artifacts/plot.png"}
    for name, digest in record["files"].items():
        assert digest == "sha256:" + hashlib.sha256((folder / name).read_bytes()).hexdigest()
    for path in [folder, *folder.rglob("*")]:
        assert not path.stat().st_mode & 0o222, path
    assert ch.command(f"EXISTS DATABASE {database}") == 1
    assert ch.command(f"SELECT count() FROM {database}.t") == 500

    # 7. Uncommitted change: run fails; with --force it runs and records the dirty path.
    commit_all(repo, "first run")
    (repo / "notes.txt").write_text("uncommitted\n")
    refused = hermetic(repo, "run", "Q0001")
    assert refused.returncode != 0 and "commit first, or use --force" in refused.stderr
    forced = hermetic(repo, "run", "Q0001", "--force")
    assert forced.returncode == 0, forced.stdout + forced.stderr
    forced_record = json.loads((run_folder(repo, forced) / "run.json").read_text())
    assert forced_record["forced"] is True and forced_record["dirty_paths"] == ["notes.txt"]

    # 8. A failing cell: status failed, run kept on disk, non-zero exit.
    (repo / "notes.txt").unlink()
    notebook.write_text(test_notebook("Q0001", TEST_CELLS + FAILING_CELL))
    commit_all(repo, "failing notebook")
    failed = hermetic(repo, "run", "Q0001")
    assert failed.returncode != 0
    assert "Status: failed" in failed.stdout
    failed_folder = run_folder(repo, failed)
    failed_record = json.loads((failed_folder / "run.json").read_text())
    assert failed_record["status"] == "failed" and failed_record["exit_code"] != 0
    assert failed_record["failed_stage"] == "running the notebook"
    assert "the run failed while running the notebook" in failed.stderr
    assert (failed_folder / "export.log").stat().st_size > 0
    errors = [q for q in failed_record["queries"] if q["exception"]]
    assert errors and "does_not_exist" in errors[0]["query"]

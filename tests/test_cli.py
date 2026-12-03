from pathlib import Path

import pytest
from conftest import fake_task

from hermetic import cli
from hermetic.meta import Meta
from hermetic.project import Project


@pytest.fixture
def in_project(project, monkeypatch):
    monkeypatch.chdir(project.root)
    for key in ("HERMETIC_TASK", "HERMETIC_ROOT"):
        monkeypatch.delenv(key, raising=False)
    return project


def test_error_and_hint_on_stderr_nfr_3(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("HERMETIC_TASK", raising=False)
    assert cli.main(["status"]) == 1
    err = capsys.readouterr().err
    assert err.startswith("error: no Hermetic project found")
    assert "hint: run 'hermetic init'" in err


def test_status_table_fr_status_1(in_project, capsys):
    fake_task(in_project, "demo", "accepted", shared=True)
    fake_task(in_project, "second")
    assert cli.main(["status"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].split() == ["TASK", "STATUS", "SHARED", "LAST", "RUN"]
    assert out[1].split() == ["demo", "accepted", "yes", "-"]
    assert out[2].split() == ["second", "working", "-", "-"]


def test_status_details_fr_status_1(in_project, capsys):
    fake_task(in_project, "demo", "failed")
    assert cli.main(["status", "demo"]) == 0
    out = capsys.readouterr().out
    assert "task:        demo" in out and "status:      failed" in out


def test_details_format_with_run():
    meta = Meta(
        task="t",
        created="c",
        status="ready",
        run={
            "success": True,
            "started": "s",
            "finished": "f",
            "started_by": "agent",
            "exit_code": 0,
            "code": {"main.py": "x"},
            "inputs": {".docs/a": [{"path": ".docs/a", "sha256": "y"}]},
            "outputs": [{"path": "o.txt", "size": 3, "sha256": "abcdef0123456789"}],
            "environment": {"python": "Python 3.13"},
        },
    )
    text = cli.format_details(Project(Path("/p")), meta)
    assert "artifact:    o.txt (3 bytes" in text and "input:       .docs/a (1 file(s))" in text


def test_cli_agent_accept_refused_fr_ag_2(in_project, monkeypatch, capsys):
    fake_task(in_project, "demo", "ready")
    monkeypatch.setenv("HERMETIC_TASK", "demo")
    monkeypatch.setenv("HERMETIC_ROOT", str(in_project.root))
    assert cli.main(["accept", "demo"]) == 1
    assert "cannot be run from a task session" in capsys.readouterr().err


def test_reason_required(in_project, capsys):
    with pytest.raises(SystemExit):
        cli.main(["reject", "demo"])


def test_permission_error_on_records_gets_standalone_hint(in_project, monkeypatch, capsys):
    def denied(ctx, task):
        raise PermissionError(13, "Permission denied", str(in_project.lock_file))

    monkeypatch.setattr(cli.commands, "status", denied)
    assert cli.main(["status"]) == 1
    err = capsys.readouterr().err
    assert err.startswith("error: Permission denied: ")
    assert "hint: run 'hermetic run' / 'hermetic fail' as a standalone command" in err


def test_other_os_error_is_clean(in_project, monkeypatch, capsys):
    def broken(ctx, task):
        raise FileNotFoundError(2, "No such file or directory", "/somewhere")

    monkeypatch.setattr(cli.commands, "status", broken)
    assert cli.main(["status"]) == 1
    err = capsys.readouterr().err
    assert err == "error: No such file or directory: /somewhere\n"


def test_start_cli_refuses_without_tty(in_project, capsys):
    fake_task(in_project, "demo")
    assert cli.main(["start", "demo"]) == 1  # pytest's stdin is not a terminal
    assert "interactive terminal" in capsys.readouterr().err

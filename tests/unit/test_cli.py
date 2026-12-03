"""cli.py: the host interface of README 6.1; only `init` works in phase 1 (FR-INIT-*)."""

from pathlib import Path

import pytest

from hermetic import cli, state
from hermetic.paths import Project
from tests.unit.helpers import commit_all, git, make_repo, make_task

OTHER_COMMANDS = [
    ["task", "create", "demo"],
    ["task", "rm", "demo"],
    ["task", "rm", "demo", "--force"],
    ["task", "ps"],
    ["task", "ps", "-a"],
    ["container", "up", "demo"],
    ["container", "down", "demo"],
    ["sub", "ps"],
    ["sub", "ps", "-a"],
    ["sub", "run", "demo", "v1"],
    ["sub", "run", "demo", "v1", "--quiet"],
    ["sub", "logs", "demo", "v1"],
    ["sub", "logs", "demo", "v1", "-f"],
    ["sub", "inspect", "demo", "v1"],
    ["sub", "accept", "demo", "v1", "--quiet"],
    ["sub", "reject", "demo", "v1", "--reason", "wrong method", "--quiet"],
]


def test_fr_init_1_init_command(in_tmp: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["init"]) == 0
    out = capsys.readouterr().out
    assert "created .hermetic.yml" in out
    assert Project.find(in_tmp)
    assert cli.main(["init"]) == 0
    assert "nothing changed" in capsys.readouterr().out


@pytest.mark.parametrize("argv", OTHER_COMMANDS)
def test_fr_init_4_other_commands_need_a_project(
    in_tmp: Path, capsys: pytest.CaptureFixture[str], argv: list[str]
) -> None:
    assert cli.main(argv) == 1
    err = capsys.readouterr().err
    assert "error: not a Hermetic project" in err
    assert "hint:" in err and "hermetic init" in err


NOT_IMPLEMENTED = [a for a in OTHER_COMMANDS if a[:2] != ["sub", "ps"]]


@pytest.mark.parametrize("argv", NOT_IMPLEMENTED)
def test_other_commands_not_implemented_yet(
    in_tmp: Path, capsys: pytest.CaptureFixture[str], argv: list[str]
) -> None:
    cli.main(["init"])
    capsys.readouterr()
    assert cli.main(argv) == 1
    err = capsys.readouterr().err
    assert "not implemented yet" in err


def test_fr_conf_1_other_commands_load_config(
    in_tmp: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cli.main(["init"])
    (in_tmp / ".hermetic.yml").write_text("image: x\nbogus: 1\n")
    capsys.readouterr()
    assert cli.main(["sub", "ps"]) == 1
    assert "unknown key" in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv",
    [["task", "create", "Bad-Name"], ["sub", "run", "demo", "v01"], ["sub", "logs", "../x", "v1"]],
)
def test_sr3_cli_validates_names(
    in_tmp: Path, capsys: pytest.CaptureFixture[str], argv: list[str]
) -> None:
    cli.main(["init"])
    capsys.readouterr()
    assert cli.main(argv) == 1
    assert "invalid" in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["task"],
        ["bogus"],
        ["sub", "reject", "demo", "v1"],  # --reason is required
        ["sub", "run", "demo"],
        ["task", "ps", "extra"],
    ],
)
def test_usage_errors_exit_2(in_tmp: Path, argv: list[str]) -> None:
    with pytest.raises(SystemExit) as e:
        cli.main(argv)
    assert e.value.code == 2


def test_help_lists_all_nouns(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as e:
        cli.main(["--help"])
    assert e.value.code == 0
    out = capsys.readouterr().out
    for noun in ("init", "task", "container", "sub"):
        assert noun in out


def _submit(project: Project, repo: Path, version: str) -> str:
    git(
        repo, "bundle", "create", "-q", str(project.drop_entry("demo", f"{version}.bundle")), "HEAD"
    )
    return git(repo, "rev-parse", "HEAD")


def test_fr_ing_1_every_command_ingests_first(
    in_tmp: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cli.main(["init"])
    project = Project(in_tmp)
    make_task(project)
    repo = make_repo(in_tmp / "agent_ws")
    _submit(project, repo, "v1")
    project.drop_entry("demo", "v2.bundle").write_bytes(b"garbage")
    capsys.readouterr()
    assert cli.main(["container", "up", "demo"]) == 1  # not implemented, but ingest ran
    err = capsys.readouterr().err
    assert "ingested demo v1" in err
    assert "rejected submission file demo/v2.bundle: not a git bundle" in err
    assert state.get(project, "demo", "v1", state="waiting")


def test_preamble_runs_recovery(in_tmp: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cli.main(["init"])
    project = Project(in_tmp)
    make_task(project)
    repo = make_repo(in_tmp / "agent_ws")
    _submit(project, repo, "v1")
    tmp = project.waiting_tmp("demo", "v1")
    tmp.mkdir()
    project.drop_entry("demo", "v1.bundle").rename(tmp / "bundle")
    capsys.readouterr()
    assert cli.main(["sub", "ps"]) == 0
    captured = capsys.readouterr()
    assert "recovery: demo v1: undid interrupted ingest" in captured.err
    assert "ingested demo v1" in captured.err
    assert "demo  v1" in captured.out


def test_fr_rev_9_sub_ps_columns_and_all(in_tmp: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cli.main(["init"])
    project = Project(in_tmp)
    make_task(project)
    repo = make_repo(in_tmp / "agent_ws")
    _submit(project, repo, "v1")
    long = "A very long description " * 5
    (repo / "manifest.yml").write_text(
        f"description: {long}\nmethodology: m\noutputs: [placeholder.txt]\n"
    )
    commit_all(repo, "second")
    _submit(project, repo, "v2")
    cli.main(["sub", "ps"])
    sub = state.get(project, "demo", "v1")
    state.move(project, sub, "rejected")
    capsys.readouterr()
    assert cli.main(["sub", "ps"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].split() == [
        "TASK",
        "VERSION",
        "STATE",
        "RUN",
        "STATUS",
        "SUBMITTED",
        "DESCRIPTION",
    ]
    assert len(out) == 2 and out[1].split()[:4] == ["demo", "v2", "waiting", "not_run"]
    assert out[1].endswith("...") and len(out[1].split("  ")[-1].strip()) <= 60
    assert cli.main(["sub", "ps", "-a"]) == 0
    rows = capsys.readouterr().out.splitlines()[1:]
    assert [r.split()[:3] for r in rows] == [["demo", "v1", "rejected"], ["demo", "v2", "waiting"]]
    assert "Placeholder submission of task demo" in rows[0]


def test_agent_text_sanitised_in_sub_ps_and_ingest_messages(
    in_tmp: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cli.main(["init"])
    project = Project(in_tmp)
    make_task(project)
    repo = make_repo(in_tmp / "agent_ws")
    (repo / "manifest.yml").write_text(
        'description: "evil \\e]0;x\\a\\e[2J"\nmethodology: m\noutputs: [placeholder.txt]\n'
    )
    commit_all(repo, "evil")
    _submit(project, repo, "v1")
    project.drop_entry("demo", "v2.bundle").write_bytes(b"\x1b[2Jgarbage")
    capsys.readouterr()
    assert cli.main(["sub", "ps"]) == 0
    captured = capsys.readouterr()
    assert "\x1b" not in captured.out and "\x07" not in captured.out
    assert "evil ?]0;x??[2J" in captured.out
    assert "\x1b" not in captured.err


def test_unexpected_oserror_is_reported_cleanly(
    in_tmp: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    cli.main(["init"])

    def boom(project: Project) -> list[str]:
        raise OSError(28, "No space left on device", "/x")

    monkeypatch.setattr(cli.ingest, "recover", boom)
    capsys.readouterr()
    assert cli.main(["sub", "ps"]) == 1
    err = capsys.readouterr().err
    assert err.startswith("error: No space left on device: /x") and "Traceback" not in err

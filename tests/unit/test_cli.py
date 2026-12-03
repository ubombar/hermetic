"""cli.py: the host interface of README 6.1; only `init` works in phase 1 (FR-INIT-*)."""

from pathlib import Path

import pytest

from hermetic import cli
from hermetic.paths import Project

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


@pytest.mark.parametrize("argv", OTHER_COMMANDS)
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

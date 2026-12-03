"""agent_cli.py: `hermetic-agent` interface of README 6.2 (not implemented in phase 1)."""

import pytest

from hermetic import agent_cli


@pytest.mark.parametrize("command", ["test", "submit", "_run", "_bootstrap"])
def test_commands_exist_but_not_implemented(
    command: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert agent_cli.main([command]) == 1
    assert "not implemented yet" in capsys.readouterr().err


def test_fr_agent_8_commands_take_no_arguments() -> None:
    with pytest.raises(SystemExit) as e:
        agent_cli.main(["submit", "v1"])
    assert e.value.code == 2


def test_internal_commands_hidden_from_help(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        agent_cli.main(["--help"])
    out = capsys.readouterr().out
    assert "test" in out and "submit" in out
    assert "_run" not in out and "_bootstrap" not in out

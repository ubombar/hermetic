"""agent_cli.py: `hermetic-agent` interface of README 6.2 (not implemented in phase 1)."""

from pathlib import Path

import pytest

from hermetic import agent_cli
from tests.unit.helpers import make_repo


def _env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    ws = make_repo(tmp_path / "ws")
    for name, sub in (("HISTORY", "h"), ("RUNS", "runs"), ("SUBMISSIONS", "sub")):
        (tmp_path / sub).mkdir()
        monkeypatch.setenv(f"HERMETIC_{name}_DIR", str(tmp_path / sub))
    monkeypatch.setenv("HERMETIC_WORKSPACE_DIR", str(ws))
    return ws


def test_fr_agent_7_submit_reports_version(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _env(monkeypatch, tmp_path)
    assert agent_cli.main(["submit"]) == 0
    out = capsys.readouterr().out
    assert "Submitted v1" in out and "researcher will run and review v1" in out
    assert (tmp_path / "sub" / "v1.bundle").is_file()


def test_fr_agent_1_submit_reports_problems(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ws = _env(monkeypatch, tmp_path)
    (ws / "main.py").write_text("changed\n")
    assert agent_cli.main(["submit"]) == 1
    out = capsys.readouterr().out
    assert "nothing was submitted" in out and "uncommitted changes" in out
    assert list((tmp_path / "sub").iterdir()) == []


@pytest.mark.parametrize("command", ["test", "_run", "_bootstrap"])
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

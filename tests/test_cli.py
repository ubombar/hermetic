"""SPEC 3.8 help, 3.9 commands inside an agent's worktree."""

from pathlib import Path

import pytest
from click.testing import CliRunner

from hermetic.agent import prepare
from hermetic.cli import main
from hermetic.new import new
from hermetic.repo import agent_question


@pytest.fixture
def worktree(initialised: Path) -> Path:
    new(initialised, [], "q", "c")
    new(initialised, [], "other", "c")
    path = initialised / ".claude/worktrees/q0001"
    prepare(initialised, "Q0001", path)
    return path


def invoke(cwd: Path, *args: str, env: dict[str, str] | None = None):
    import os

    old = Path.cwd()
    os.chdir(cwd)
    try:
        env = {
            "HERMETIC_QUESTION": "",
            "HERMETIC_CLICKHOUSE_USER": "u",  # so the bad port, not a missing user, is reported
            "HERMETIC_CLICKHOUSE_PORT": "x",
            **(env or {}),
        }
        return CliRunner().invoke(main, list(args), env=env, prog_name="hermetic")
    finally:
        os.chdir(old)


def test_agent_question_signals(initialised: Path, worktree: Path):
    assert agent_question(initialised, {}) is None
    assert agent_question(initialised, {"HERMETIC_QUESTION": "q0002"}) == "Q0002"
    assert agent_question(initialised, {"HERMETIC_QUESTION": "junk"}) is None
    assert agent_question(worktree, {}) == "Q0001"  # the workspace link
    (worktree / "workspace").unlink()
    assert agent_question(worktree, {}) == "Q0001"  # the .claude/worktrees/q0001 path


@pytest.mark.parametrize(
    ("args", "code"),
    [
        (["new", "t"], 1),
        (["init"], 1),
        (["agent", "Q0002"], 1),
        (["ps"], 1),
        (["doctor"], 1),
        (["run", "Q0002"], 1),
        (["nb", "open", "Q0002"], 2),  # nb: hermetic's own refusals exit 2 (SPEC 3.4)
    ],
)
def test_other_commands_steer_the_agent(worktree: Path, args: list[str], code: int):
    """SPEC 3.9: only nb, run and finish, for the worktree's own question."""
    result = invoke(worktree, *args)
    assert result.exit_code == code
    assert result.output.startswith("error: `hermetic ")
    assert (
        "is not available inside the agent worktree of Q0001. If you are the research"
        in result.output
    )
    assert "run `hermetic finish`" in result.output and result.output.count("\n") == 1


def test_own_commands_take_the_id_from_the_worktree(worktree: Path, initialised: Path):
    result = invoke(worktree, "run")  # resolves Q0001, then fails on ClickHouse settings
    assert "HERMETIC_CLICKHOUSE_PORT" in result.output
    result = invoke(worktree, "finish")
    assert "Q0001 has no run yet" in result.output
    result = invoke(initialised, "run")
    assert "give the workspace ID, e.g. hermetic run Q0001" in result.output
    result = invoke(initialised, "finish", "Q0001")
    assert "runs inside the agent's worktree" in result.output
    result = invoke(initialised, "new", "t", env={"HERMETIC_QUESTION": "Q0001"})
    assert "is not available inside the agent worktree of Q0001" in result.output


def test_help(initialised: Path):
    overview = invoke(initialised, "help")
    assert overview.exit_code == 0 and "How it works:" in overview.output
    assert "hermetic nb start → nb append/replace … → nb check → commit" in overview.output
    assert "→ hermetic run → commit → hermetic finish" in overview.output
    assert invoke(initialised, "--help").output == overview.output
    details = invoke(initialised, "help", "finish")
    assert "Usage: hermetic finish [OPTIONS] [ID]" in details.output
    assert "no command 'x'" in invoke(initialised, "help", "x").output

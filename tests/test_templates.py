"""Template texts (README 6.3, 6.5)."""

from hermetic.commands import render


def test_claude_rules_fixed_rules():
    text = render("claude_rules.md", "demo")
    assert "`demo`" in text and "{{task}}" not in text
    for phrase in (
        "Work only in this workspace",
        "read-only",
        "Declare every input",
        "HERMETIC_OUT_DIR",
        "Use only the database named by `HERMETIC_DB`",
        "CREATE DATABASE IF NOT EXISTS",
        "never modify tables in another database",
        "Commit your work",
        "hermetic run",
        'hermetic fail --reason "<why>"',
        "message the coordinator session",
        "Never edit `.claude/`",
        "Never retry indefinitely",
        "longest Bash timeout",
        "background",
        "`hermetic status` shows your own task",
    ):
        assert phrase in text, phrase


def test_coordinator_instructions():
    text = render("COORDINATOR.md")
    assert "hermetic start" not in text
    assert "start the task session yourself" in text
    assert "only on the researcher's explicit decision" in text
    assert "as information" in text
    assert "Never do research yourself" in text


def test_workspace_template_names_task():
    assert 'name = "demo"' in render("workspace/pyproject.toml", "demo")

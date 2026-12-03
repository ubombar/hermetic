"""Templates of README 6.6: workspace (FR-TASK-3/4 preparation) and CLAUDE.md (FR-TASK-5)."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from hermetic.errors import HermeticError
from hermetic.manifest import parse_text
from hermetic.outputs import evaluate, succeeded
from hermetic.tasks import claude_md_template, workspace_template


def test_workspace_template_files() -> None:
    files = workspace_template("demo")
    assert sorted(files) == [
        ".gitignore", ".python-version", "main.py", "manifest.yml", "pyproject.toml"
    ]  # fmt: skip
    assert files[".gitignore"].splitlines() == ["out/", ".venv/"]
    assert files[".python-version"].strip() == "3.13"
    assert 'name = "demo"' in files["pyproject.toml"]
    assert "__TASK__" not in "".join(files.values())


def test_workspace_template_runs_and_satisfies_its_manifest(tmp_path: Path) -> None:
    """The template's main.py writes its declared output to $HERMETIC_OUT_DIR (README 6.6)."""
    files = workspace_template("demo")
    work = tmp_path / "workspace"
    work.mkdir()
    for name, text in files.items():
        (work / name).write_text(text)
    out = tmp_path / "out"
    result = subprocess.run(
        [sys.executable, "main.py"],
        cwd=work,
        env={**os.environ, "HERMETIC_OUT_DIR": str(out)},
        check=False,
    )
    manifest, problems = parse_text(files["manifest.yml"])
    assert problems == [] and manifest is not None
    report = evaluate(out, manifest)
    assert succeeded(result.returncode, report)
    assert report.undeclared == []
    assert manifest.inputs == ()


def test_claude_md_template_contents() -> None:
    text = claude_md_template("rtt_study")
    assert "__TASK__" not in text and "rtt_study" in text
    researcher, _, rules = text.partition("## Hermetic rules")
    assert "Objectives" in researcher and "Hypotheses" in researcher
    for required in (
        "/workspace",
        "/hermetic/history",
        "/hermetic/runs",
        "/hermetic/submissions",
        "HERMETIC_OUT_DIR",
        "hermetic-agent test",
        "hermetic-agent submit",
        "background",
        "one submission open at a time",
        "/hermetic/history/tasks/rtt_study/",
        "stop and explain",
        "trailing `/`",
        "overlap",
        "editable",
        "reason.txt",
    ):
        assert required in rules, required


def test_sr3_templates_validate_task_name() -> None:
    with pytest.raises(HermeticError):
        workspace_template("../evil")
    with pytest.raises(HermeticError):
        claude_md_template("Bad Name")

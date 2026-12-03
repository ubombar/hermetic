"""agent.py: `hermetic-agent submit` (FR-AGENT-1, FR-AGENT-5 to FR-AGENT-8), end to end."""

import subprocess
from pathlib import Path

import pytest

from hermetic import agent, gitops, ingest, state
from hermetic.errors import HermeticError
from hermetic.paths import Project
from tests.unit.helpers import GIT_ENV, commit_all, git, make_repo, make_task


@pytest.fixture
def setup(project: Project, tmp_path: Path) -> tuple[Project, agent.AgentPaths]:
    """A host project with task `demo`, and agent paths pointing at its directories."""
    make_task(project, "demo")
    make_repo(project.workspace("demo"))
    paths = agent.AgentPaths(
        workspace=project.workspace("demo"),
        history=project.history,
        runs=project.runs_dir("demo"),
        submissions=project.drop_dir("demo"),
    )
    return project, paths


def test_paths_from_env() -> None:
    assert agent.AgentPaths.from_env({}) == agent.AgentPaths()
    paths = agent.AgentPaths.from_env({"HERMETIC_RUNS_DIR": "/x", "HERMETIC_WORKSPACE_DIR": "/w"})
    assert paths.runs == Path("/x") and paths.workspace == Path("/w")
    assert paths.submissions == Path("/hermetic/submissions")


def test_fr_agent_5_next_version_empty(tmp_path: Path) -> None:
    paths = agent.AgentPaths(tmp_path / "ws", tmp_path / "h", tmp_path / "runs", tmp_path / "sub")
    assert agent.next_version(paths) == "v1"


def test_fr_agent_5_next_version_with_gaps_and_runs(tmp_path: Path) -> None:
    runs, drop = tmp_path / "runs", tmp_path / "sub"
    for d in ("waiting/v2", "accepted/v3", "rejected/v1", "waiting/v4.tmp"):
        (runs / d).mkdir(parents=True)
    drop.mkdir()
    paths = agent.AgentPaths(tmp_path / "ws", tmp_path / "h", runs, drop)
    assert agent.next_version(paths) == "v5"
    (drop / "v6.bundle").write_bytes(b"")
    assert agent.next_version(paths) == "v7"
    (runs / "rejected" / "invalid_20261203T101500Z_v9").mkdir()
    assert agent.next_version(paths) == "v10"
    for junk in ("v010.bundle", ".submit-x.tmp", "v11.bundle.tmp", "notes.txt"):
        (drop / junk).write_bytes(b"")
    (runs / "waiting" / "v012").mkdir()
    assert agent.next_version(paths) == "v10"


def test_fr_agent_6_7_submit_then_host_ingest(setup: tuple[Project, agent.AgentPaths]) -> None:
    project, paths = setup
    head = git(paths.workspace, "rev-parse", "HEAD")
    result = agent.submit(paths)
    assert result.problems == [] and result.version == "v1" and result.commit == head
    assert [p.name for p in paths.submissions.iterdir()] == ["v1.bundle"]
    report = ingest.run(project)
    assert report.ingested == [("demo", "v1")]
    status = state.get(project, "demo", "v1", state="waiting").status()
    assert status.commit == head and status.run_status == "not_run" and status.task == "demo"
    assert list(paths.submissions.iterdir()) == []
    # The next submission gets the next number, from the runs directory.
    (paths.workspace / "main.py").write_text((paths.workspace / "main.py").read_text() + "\n")
    second = commit_all(paths.workspace, "second")
    result = agent.submit(paths)
    assert result.version == "v2"
    ingest.run(project)
    assert state.get(project, "demo", "v2").status().commit == second


def test_as_14_rewriting_history_after_ingest(setup: tuple[Project, agent.AgentPaths]) -> None:
    project, paths = setup
    (paths.workspace / "main.py").write_text("print('v1')\n")
    head = commit_all(paths.workspace, "v1 code")
    assert agent.submit(paths).version == "v1"
    ingest.run(project)
    git(paths.workspace, "reset", "-q", "--hard", "HEAD~1")
    git(paths.workspace, "reflog", "expire", "--expire=now", "--all")
    git(paths.workspace, "gc", "-q", "--prune=now")
    code = project.root / "export"
    gitops.export_tree(gitops.mirror_args(project.mirror), head, code)
    assert (code / "main.py").read_text() == "print('v1')\n"


@pytest.mark.parametrize("change", ["modify", "untracked", "staged"])
def test_fr_agent_1_submit_refuses_uncommitted_changes(
    setup: tuple[Project, agent.AgentPaths], change: str
) -> None:
    _, paths = setup
    ws = paths.workspace
    if change == "modify":
        (ws / "main.py").write_text("changed\n")
    elif change == "untracked":
        (ws / "new.py").write_text("x\n")
    else:
        (ws / "new.py").write_text("x\n")
        git(ws, "add", "new.py")
    result = agent.submit(paths)
    assert result.version is None
    assert any("uncommitted changes" in p for p in result.problems)
    assert list(paths.submissions.iterdir()) == []


def test_out_dir_is_ignored(setup: tuple[Project, agent.AgentPaths]) -> None:
    _, paths = setup
    (paths.workspace / "out").mkdir()
    (paths.workspace / "out" / "placeholder.txt").write_text("x")
    assert agent.submit(paths).version == "v1"


def test_fr_agent_1_submit_refuses_failing_checks(setup: tuple[Project, agent.AgentPaths]) -> None:
    _, paths = setup
    git(paths.workspace, "rm", "-q", "uv.lock")
    (paths.workspace / "manifest.yml").write_text("description: d\ninputs: [docs/none.md]\n")
    commit_all(paths.workspace, "broken")
    result = agent.submit(paths)
    assert result.version is None
    text = "\n".join(result.problems)
    assert "uv.lock is missing" in text and "methodology" in text
    assert list(paths.submissions.iterdir()) == []


def test_fr_agent_1_submit_checks_inputs_in_history(
    setup: tuple[Project, agent.AgentPaths],
) -> None:
    project, paths = setup
    manifest = "\n".join(
        [
            "description: d",
            "methodology: m",
            "inputs: [docs/notes.md]",
            "outputs: [placeholder.txt]",
        ]
    )
    (paths.workspace / "manifest.yml").write_text(manifest)
    commit_all(paths.workspace, "inputs")
    assert "input docs/notes.md does not exist" in agent.submit(paths).problems[0]
    (project.history / "docs").mkdir()
    (project.history / "docs" / "notes.md").write_text("n")
    assert agent.submit(paths).version == "v1"


def test_submit_without_repository(tmp_path: Path) -> None:
    (tmp_path / "ws").mkdir()
    (tmp_path / "sub").mkdir()
    paths = agent.AgentPaths(tmp_path / "ws", tmp_path / "h", tmp_path / "runs", tmp_path / "sub")
    result = agent.submit(paths)
    assert result.version is None and "cannot read the git repository" in result.problems[0]


def test_submit_without_submissions_directory(setup: tuple[Project, agent.AgentPaths]) -> None:
    _, paths = setup
    paths.submissions.rmdir()
    with pytest.raises(HermeticError, match="submissions directory"):
        agent.submit(paths)


def test_submit_falls_back_when_links_unsupported(
    setup: tuple[Project, agent.AgentPaths], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, paths = setup

    def no_link(*args: object, **kwargs: object) -> None:
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(agent.os, "link", no_link)
    assert agent.submit(paths).version == "v1"
    assert [p.name for p in paths.submissions.iterdir()] == ["v1.bundle"]


def test_submit_never_replaces_an_existing_bundle(
    setup: tuple[Project, agent.AgentPaths], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, paths = setup
    monkeypatch.setattr(agent, "next_version", lambda p: "v1")
    (paths.submissions / "v1.bundle").write_bytes(b"earlier")
    with pytest.raises(HermeticError, match="appeared while submitting"):
        agent.submit(paths)
    assert (paths.submissions / "v1.bundle").read_bytes() == b"earlier"
    assert [p.name for p in paths.submissions.iterdir()] == ["v1.bundle"]


def test_submit_reports_unexportable_head(setup: tuple[Project, agent.AgentPaths]) -> None:
    _, paths = setup
    blob = subprocess.run(
        ["git", "-C", str(paths.workspace), "hash-object", "-w", "--stdin"],
        input="x" * 5000, env=GIT_ENV, capture_output=True, text=True, check=True,
    ).stdout.strip()  # fmt: skip
    git(paths.workspace, "update-index", "--add", "--cacheinfo", f"120000,{blob},link")
    git(paths.workspace, "commit", "-q", "-m", "long link")
    result = agent.submit(paths)
    assert result.version is None
    assert any("longer than 4096" in p for p in result.problems), result.problems

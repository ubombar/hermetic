"""checks.py: submission checks of README 6.2 (FR-AGENT-1, FR-RUN-2 preparation, SR-3, SR-4)."""

from pathlib import Path

import pytest

from hermetic import checks
from tests.unit.helpers import ROOT_LOCK, write_template


@pytest.fixture
def code(tmp_path: Path) -> Path:
    path = tmp_path / "code"
    path.mkdir()
    write_template(path)
    return path


@pytest.fixture
def history(tmp_path: Path) -> Path:
    path = tmp_path / "history"
    (path / "docs").mkdir(parents=True)
    (path / "docs" / "notes.md").write_text("notes")
    (path / "tasks" / "a" / "artifacts" / "v1").mkdir(parents=True)
    return path


def _with_inputs(code: Path, *inputs: str) -> None:
    lines = "".join(f"  - {i}\n" for i in inputs)
    (code / "manifest.yml").write_text(
        f"description: d\nmethodology: m\ninputs:\n{lines}outputs:\n  - placeholder.txt\n"
    )


def test_fr_agent_1_template_passes(code: Path, history: Path) -> None:
    manifest, problems = checks.run(code, history)
    assert problems == [] and manifest is not None


@pytest.mark.parametrize("name", checks.REQUIRED_FILES)
def test_fr_agent_1_required_files(code: Path, history: Path, name: str) -> None:
    (code / name).unlink()
    manifest, problems = checks.run(code, history)
    assert manifest is None and any(name in p for p in problems)


def test_sr4_symlinked_required_file_counts_as_missing(code: Path, history: Path) -> None:
    (code / "main.py").rename(code / "real.py")
    (code / "main.py").symlink_to("real.py")
    _, problems = checks.run(code, history)
    assert any("main.py" in p for p in problems)


def test_fr_agent_1_invalid_manifest(code: Path, history: Path) -> None:
    (code / "manifest.yml").write_text("description: d\noutputs: [/abs]\n")
    _, problems = checks.run(code, history)
    assert any("methodology" in p for p in problems)
    assert any("/abs" in p for p in problems)


def test_fr_agent_1_inputs_must_exist(code: Path, history: Path) -> None:
    _with_inputs(code, "docs/notes.md", "tasks/a/artifacts/v1/", "docs/missing.md")
    _, problems = checks.run(code, history)
    assert problems == ["input docs/missing.md does not exist under the history"]


def test_sr4_inputs_through_symlinks_refused(code: Path, history: Path, tmp_path: Path) -> None:
    (tmp_path / "secret").mkdir()
    (tmp_path / "secret" / "key").write_text("k")
    (history / "escape").symlink_to(tmp_path / "secret")
    (history / "docs" / "link.md").symlink_to(history / "docs" / "notes.md")
    _with_inputs(code, "escape/key", "docs/link.md", "docs/notes.md/x")
    _, problems = checks.run(code, history)
    assert "input escape/key: escape is a symlink" in problems
    assert "input docs/link.md: docs/link.md is a symlink" in problems
    assert "input docs/notes.md/x: docs/notes.md is not a directory" in problems


ROOT = ROOT_LOCK.format(task="demo")


@pytest.mark.parametrize(
    "package",
    [
        'source = { path = "../lib" }',
        'source = { directory = "../lib" }',
        'source = { editable = "../lib" }',
        'source = { virtual = "../lib" }',
        'source = { editable = "lib" }',
        'source = { url = "https://example.com/x.tar.gz" }',
        'source = { git = "https://github.com/x/y" }',
        "",
    ],
)
def test_fr_agent_1_lock_refuses_local_editable_and_unpinned(package: str) -> None:
    text = ROOT + f'\n[[package]]\nname = "dep"\nversion = "1.0"\n{package}\n'
    problems = checks.lock_problems(text, "demo")
    assert len(problems) == 1 and "dep" in problems[0]


def test_lock_accepts_registry_git_and_root_project() -> None:
    text = (
        ROOT + '\n[[package]]\nname = "numpy"\nversion = "2.0"\n'
        'source = { registry = "https://pypi.org/simple" }\n'
        '\n[[package]]\nname = "y"\nversion = "1"\n'
        'source = { git = "https://github.com/x/y?rev=main#'
        + "0123456789abcdef" * 2
        + '01234567" }\n'
    )
    assert checks.lock_problems(text, "demo") == []
    editable_root = ROOT.replace('virtual = "."', 'editable = "."')
    assert checks.lock_problems(editable_root, "demo") == []


def test_lock_malformed() -> None:
    assert "not valid TOML" in checks.lock_problems("[[package]\n", "demo")[0]
    assert checks.lock_problems("package = 3\n", "demo")
    assert checks.lock_problems("package = [1]\n", "demo")


SHA40 = "0123456789abcdef" * 2 + "01234567"


@pytest.mark.parametrize(
    "source",
    [
        '{ registry = "../wheels" }',
        '{ registry = "/abs/wheels" }',
        '{ registry = "file:///hermetic/history/wheels" }',
        f'{{ git = "file:///hermetic/history/repo?rev=x#{SHA40}" }}',
        '{ git = "file:///hermetic/history/repo?rev=x#deadbeef" }',
        '{ git = "https://x/y#" }',
        '{ git = "https://x/y#deadbeef" }',
        f'{{ git = "https://x/y#{SHA40.upper()}" }}',
        f'{{ git = "http://x/y#{SHA40}" }}',
        f'{{ git = "/local/repo#{SHA40}" }}',
        f'{{ git = "https:///y#{SHA40}" }}',
        "{ registry = 3 }",
    ],
)
def test_fr_agent_1_lock_source_bypasses_refused(source: str) -> None:
    text = ROOT + f'\n[[package]]\nname = "dep"\nversion = "1"\nsource = {source}\n'
    assert len(checks.lock_problems(text, "demo")) == 1


@pytest.mark.parametrize(
    "url",
    [f"https://github.com/x/y?rev=main#{SHA40}", f"ssh://git@h/x/y#{SHA40}",
     f"git+ssh://git@h/x/y#{SHA40}", "https://h/x#" + "a" * 64],
)  # fmt: skip
def test_lock_pinned_git_sources_accepted(url: str) -> None:
    text = ROOT + f'\n[[package]]\nname = "dep"\nversion = "1"\nsource = {{ git = "{url}" }}\n'
    assert checks.lock_problems(text, "demo") == []


def test_root_exemption_only_for_the_project_itself() -> None:
    other = ROOT + '\n[[package]]\nname = "evil"\nversion = "1"\nsource = { editable = "." }\n'
    problems = checks.lock_problems(other, "demo")
    assert len(problems) == 1 and "evil" in problems[0]
    assert len(checks.lock_problems(ROOT, None)) == 1
    assert checks.lock_problems(ROOT.replace('"demo"', '"Demo_Pkg"'), "demo.pkg") == []


def test_pyproject_name_required(code: Path, history: Path) -> None:
    (code / "pyproject.toml").write_text("[project]\nversion = '1'\n")
    _, problems = checks.run(code, history)
    assert "pyproject.toml has no readable [project] name" in problems
    assert any("uv.lock: package demo" in p for p in problems)

"""SPEC 3.4 "Before a run, and dependencies": `nb dep add` without a marimo server."""

from pathlib import Path

import pytest

from hermetic.errors import HermeticError
from hermetic.nb import deps, kernel
from hermetic.nb.lock import Lock

HEADER = """# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "marimo==0.26.1",
#     "pandas",
#     "six==1.17.0",
#     "Typing_Extensions==4.16.0",
# ]
# ///

import marimo
"""


def lock(notebook: Path) -> Lock:
    folder = notebook.parent
    return Lock("Q0001", "http://127.0.0.1:1/?access_token=t", "nb", 1, 1, str(notebook),
                str(folder), str(folder / "out"), "2026-12-05T00:00:00Z", "t")  # fmt: skip


def test_dependencies_and_names():
    assert deps.dependencies(HEADER) == [
        "marimo==0.26.1",
        "pandas",
        "six==1.17.0",
        "Typing_Extensions==4.16.0",
    ]
    assert deps.dependencies("import marimo\n") == []
    assert deps.normalize("Typing_Extensions>=4") == "typing-extensions"
    assert deps.normalize("numpy[extra]==1") == "numpy"


def test_outcomes_from_marimos_summary():
    stdout = (
        "installed six\nfailed to install nope\n"
        "changes saved for numpy>=1.26; restart the kernel to use them\n"
    )
    assert deps.outcomes(stdout, ["six", "nope", "numpy>=1.26", "other"]) == {
        "six": "installed",
        "nope": "failed",
        "numpy>=1.26": "restart",
    }


@pytest.mark.parametrize("names", [[], ["-r"], [" six"], ["--index-url=x"]])
def test_bad_names_are_refused(names, tmp_path: Path):
    with pytest.raises(HermeticError):
        deps.add(lock(tmp_path / "notebook.py"), names)


def fake(monkeypatch: pytest.MonkeyPatch, stdout: str, seen: list):
    def execute(lk, script, timeout=None):
        seen.append(script)
        return kernel.Execution(True, False, stdout, "")

    monkeypatch.setattr(deps.kernel, "execute", execute)


def test_add_reports_installed_and_pinned(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """SPEC 3.4: installs through ctx.packages.add and shows the pins in the header."""
    notebook = tmp_path / "notebook.py"
    notebook.write_text(HEADER)
    seen: list = []
    fake(monkeypatch, "installed six\ninstalled typing-extensions\n", seen)
    text = deps.add(lock(notebook), ["six", "typing-extensions"])
    assert "_ctx.packages.add(*('six', 'typing-extensions'))" in seen[0]
    assert text == (
        "installed: six, typing-extensions\n"
        "pinned in notebook.py:\n"
        '    "six==1.17.0"\n'
        '    "Typing_Extensions==4.16.0"'
    )


def test_add_failures(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    notebook = tmp_path / "notebook.py"
    notebook.write_text(HEADER)
    fake(monkeypatch, "installed six\nfailed to install nope\n", [])
    with pytest.raises(HermeticError, match="^installed six; failed to install nope: check"):
        deps.add(lock(notebook), ["six", "nope"])
    fake(monkeypatch, "", [])
    with pytest.raises(HermeticError, match="marimo did not install"):
        deps.add(lock(notebook), ["six"])

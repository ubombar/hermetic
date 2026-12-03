"""gitops.py (phase 1 part): mirror creation with the safe git environment (DESIGN 6.1)."""

from pathlib import Path

import pytest

from hermetic import gitops
from hermetic.errors import HermeticError


def _bare(mirror: Path) -> str:
    return gitops._git(["--git-dir", str(mirror), "rev-parse", "--is-bare-repository"]).stdout


def test_fr_init_2_init_mirror_creates_bare_repo(tmp_path: Path) -> None:
    gitops.init_mirror(tmp_path / "mirror.git")
    assert (tmp_path / "mirror.git" / "HEAD").is_file()
    assert _bare(tmp_path / "mirror.git").strip() == "true"


def test_git_failure_raises(tmp_path: Path) -> None:
    with pytest.raises(HermeticError, match="git rev-parse failed"):
        gitops._git(["rev-parse", "HEAD"], cwd=tmp_path)


def test_safe_environment_ignores_global_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    (home / ".gitconfig").write_text("[user]\n\tname = Leaky\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("GIT_CONFIG_GLOBAL", raising=False)
    gitops.init_mirror(tmp_path / "m.git")
    with pytest.raises(HermeticError):
        gitops._git(["--git-dir", str(tmp_path / "m.git"), "config", "--get", "user.name"])


def test_safe_configuration_applied(tmp_path: Path) -> None:
    gitops.init_mirror(tmp_path / "m.git")
    get = ["--git-dir", str(tmp_path / "m.git"), "config", "--get"]
    assert gitops._git([*get, "core.hooksPath"]).stdout.strip() == "/dev/null"
    assert gitops._git([*get, "transfer.fsckObjects"]).stdout.strip() == "true"


def test_inherited_git_variables_removed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    gitops.init_mirror(tmp_path / "m.git")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "user.name")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "Injected")
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "nonexistent"))
    with pytest.raises(HermeticError):
        gitops._git(["--git-dir", str(tmp_path / "m.git"), "config", "--get", "user.name"])
    assert _bare(tmp_path / "m.git").strip() == "true"


def test_error_names_the_subcommand(tmp_path: Path) -> None:
    with pytest.raises(HermeticError, match=r"^git rev-parse failed"):
        gitops._git(["--git-dir", str(tmp_path / "none"), "rev-parse", "HEAD"])
    assert gitops._subcommand(["-c", "a=b", "-C", "x", "init", "--bare"]) == "init"


def test_git_variables_stripped_for_every_helper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GIT_OBJECT_DIRECTORY would hide every object if any helper passed it through."""
    from tests.unit.helpers import make_repo

    repo = make_repo(tmp_path / "ws")
    args = gitops.workspace_args(repo)
    empty = tmp_path / "empty_objects"
    empty.mkdir()
    for key, value in {
        "GIT_OBJECT_DIRECTORY": str(empty),
        "GIT_DIR": str(tmp_path / "nonexistent"),
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "core.bare",
        "GIT_CONFIG_VALUE_0": "true",
    }.items():
        monkeypatch.setenv(key, value)
    assert gitops.object_type(args, "HEAD") == "commit"  # _git
    assert gitops.read_blob(args, "HEAD", "manifest.yml", 10_000)  # read_blob
    assert len(gitops.tree_listing(args, "HEAD")) == 6  # ls-tree
    gitops.export_tree(args, "HEAD", tmp_path / "code")  # ls-tree -z and cat-file --batch
    assert (tmp_path / "code" / "main.py").is_file()

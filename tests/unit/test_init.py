"""tasks.init_project: `hermetic init` (FR-INIT-1 to FR-INIT-3, FR-CONF-2, NFR-3, AS-1)."""

import shutil
import stat
import subprocess
from pathlib import Path

import pytest

from hermetic.config import load_config, load_secrets
from hermetic.errors import HermeticError
from hermetic.fsutil import walk
from hermetic.paths import Project
from hermetic.tasks import init_project, read_template


def _snapshot(root: Path) -> dict[str, tuple[int, bytes | None]]:
    return {
        rel: (st.st_mode, (root / rel).read_bytes() if stat.S_ISREG(st.st_mode) else None)
        for rel, st in walk(root)
    }


def test_fr_init_1_creates_config_and_secrets_from_templates(tmp_path: Path) -> None:
    result = init_project(tmp_path)
    p = Project(tmp_path)
    assert p.config_file.read_text() == read_template("hermetic.yml")
    assert p.secrets_file.read_text() == read_template("secrets.env")
    assert ".hermetic.yml" in result.created and ".hermetic.secrets.env" in result.created


def test_fr_conf_2_secrets_file_private(tmp_path: Path) -> None:
    init_project(tmp_path)
    assert stat.S_IMODE(Project(tmp_path).secrets_file.stat().st_mode) == 0o600


def test_fr_init_1_never_overwrites_existing_files(tmp_path: Path) -> None:
    (tmp_path / ".hermetic.yml").write_text("image: mine\n")
    (tmp_path / ".hermetic.secrets.env").write_text("CLAUDE_CODE_OAUTH_TOKEN=keep\n")
    result = init_project(tmp_path)
    assert (tmp_path / ".hermetic.yml").read_text() == "image: mine\n"
    assert (tmp_path / ".hermetic.secrets.env").read_text() == "CLAUDE_CODE_OAUTH_TOKEN=keep\n"
    assert ".hermetic.yml" not in result.created


def test_fr_init_1_does_not_write_through_symlinks(tmp_path: Path) -> None:
    target = tmp_path / "target.txt"
    target.write_text("keep")
    root = tmp_path / "proj"
    root.mkdir()
    (root / ".hermetic.yml").symlink_to(target)
    init_project(root)
    assert target.read_text() == "keep"


def test_fr_init_2_creates_layout_and_bare_mirror(tmp_path: Path) -> None:
    init_project(tmp_path)
    p = Project(tmp_path)
    for d in (p.state_dir, p.history, p.history_tasks, p.tasks_dir, p.mirror):
        assert d.is_dir(), d
    bare = subprocess.run(
        ["git", "--git-dir", str(p.mirror), "rev-parse", "--is-bare-repository"],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    assert bare.stdout.strip() == "true"
    refs = subprocess.run(
        ["git", "--git-dir", str(p.mirror), "for-each-ref"],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    assert refs.stdout == ""
    assert Project.find(tmp_path).root == tmp_path


def test_fr_init_3_gitignore_created(tmp_path: Path) -> None:
    result = init_project(tmp_path)
    assert (tmp_path / ".gitignore").read_text() == ".hermetic/\n.hermetic.secrets.env\n"
    assert result.gitignore_added == [".hermetic/", ".hermetic.secrets.env"]


def test_fr_init_3_gitignore_appended_without_duplicates(tmp_path: Path) -> None:
    (tmp_path / ".gitignore").write_text("*.pyc\n.hermetic.secrets.env")  # no final newline
    init_project(tmp_path)
    assert (tmp_path / ".gitignore").read_text() == "*.pyc\n.hermetic.secrets.env\n.hermetic/\n"
    init_project(tmp_path)
    lines = (tmp_path / ".gitignore").read_text().splitlines()
    assert lines.count(".hermetic/") == 1 and lines.count(".hermetic.secrets.env") == 1


def test_fr_init_3_equivalent_gitignore_spellings_count(tmp_path: Path) -> None:
    original = "/.hermetic\n  /.hermetic.secrets.env  \n"
    (tmp_path / ".gitignore").write_text(original)
    assert init_project(tmp_path).gitignore_added == []
    assert (tmp_path / ".gitignore").read_text() == original


def test_as_1_init_is_idempotent(tmp_path: Path) -> None:
    init_project(tmp_path)
    (tmp_path / ".hermetic.secrets.env").write_text("CLAUDE_CODE_OAUTH_TOKEN=tok\n")
    (tmp_path / ".hermetic" / "history" / "docs").mkdir()
    before = _snapshot(tmp_path)
    result = init_project(tmp_path)
    assert result.created == [] and result.gitignore_added == []
    assert _snapshot(tmp_path) == before


def test_init_refuses_file_where_directory_expected(tmp_path: Path) -> None:
    (tmp_path / ".hermetic").write_text("oops")
    with pytest.raises(HermeticError, match="not a directory"):
        init_project(tmp_path)


def test_nfr_3_init_writes_only_inside_project(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    init_project(root)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["proj"]
    assert sorted(p.name for p in root.iterdir()) == [
        ".gitignore", ".hermetic", ".hermetic.secrets.env", ".hermetic.yml"
    ]  # fmt: skip


def test_fr_init_3_gitignore_mode_preserved(tmp_path: Path) -> None:
    (tmp_path / ".gitignore").write_text("*.pyc\n")
    (tmp_path / ".gitignore").chmod(0o664)
    init_project(tmp_path)
    assert stat.S_IMODE((tmp_path / ".gitignore").stat().st_mode) == 0o664


def test_nfr_3_copied_project_works(tmp_path: Path) -> None:
    """Copying .hermetic.yml, .hermetic.secrets.env and .hermetic/ moves the whole setup."""
    src = tmp_path / "src"
    src.mkdir()
    init_project(src)
    (src / ".hermetic" / "history" / "docs").mkdir()
    dst = tmp_path / "dst"
    dst.mkdir()
    for name in (".hermetic.yml", ".hermetic.secrets.env"):
        shutil.copy2(src / name, dst / name)
    shutil.copytree(src / ".hermetic", dst / ".hermetic", symlinks=True)
    project = Project.find(dst)
    assert load_config(project.config_file).image == "hermetic-agent:dev"
    assert load_secrets(project.secrets_file) == {"CLAUDE_CODE_OAUTH_TOKEN": ""}
    assert (project.history / "docs").is_dir() and project.mirror.is_dir()
    assert init_project(dst).created == []

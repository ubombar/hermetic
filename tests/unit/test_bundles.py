"""gitops: bundle headers (DESIGN 6.2), fetching into the mirror (FR-ING-3, FR-ING-4)."""

from pathlib import Path

import pytest

from hermetic import gitops
from hermetic.errors import HermeticError
from tests.unit.helpers import commit_all, git, make_repo

SHA = "4f9adc41e0b3d22511c6de1a6f822e55e4735ffe"
SHA2 = "373d115cc297abae5826b3854b006c55f36345bf"


def test_parse_v2_header() -> None:
    header = gitops.parse_bundle_header(f"# v2 git bundle\n{SHA} HEAD\n\nPACK...".encode())
    assert header.version == 2 and header.prerequisites == ()
    assert header.heads == ((SHA, "HEAD"),)
    assert gitops.single_head(header) == SHA


def test_parse_v3_header_with_capabilities() -> None:
    data = f"# v3 git bundle\n@object-format=sha1\n{SHA} HEAD\n\n".encode()
    assert gitops.parse_bundle_header(data).heads == ((SHA, "HEAD"),)
    sha256 = "a" * 64
    data = f"# v3 git bundle\n@object-format=sha256\n{sha256} HEAD\n\n".encode()
    assert gitops.parse_bundle_header(data).heads == ((sha256, "HEAD"),)


def test_fr_ing_3_prerequisites_rejected() -> None:
    header = gitops.parse_bundle_header(f"# v2 git bundle\n-{SHA2} parent\n{SHA} HEAD\n\n".encode())
    assert header.prerequisites == (SHA2,)
    with pytest.raises(HermeticError, match="prerequisite"):
        gitops.single_head(header)


def test_fr_ing_3_exactly_one_head() -> None:
    two = gitops.parse_bundle_header(
        f"# v2 git bundle\n{SHA} refs/heads/main\n{SHA} HEAD\n\n".encode()
    )
    with pytest.raises(HermeticError, match="2 heads"):
        gitops.single_head(two)
    none = gitops.parse_bundle_header(b"# v2 git bundle\n\n")
    with pytest.raises(HermeticError, match="0 heads"):
        gitops.single_head(none)


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"garbage\x00\x01",
        b"# v4 git bundle\n\n",
        f"# v2 git bundle\n{SHA} HEAD\n".encode(),  # truncated: no blank line
        f"# v2 git bundle\n{SHA[:-1]} HEAD\n\n".encode(),
        f"# v2 git bundle\n{SHA.upper()} HEAD\n\n".encode(),
        f"# v2 git bundle\n{SHA}\n\n".encode(),
        f"# v2 git bundle\n{SHA} ref with spaces\n\n".encode(),
        b"# v2 git bundle\n-xyz\n\n",
        f"# v3 git bundle\n@filter=blob:none\n{SHA} HEAD\n\n".encode(),
        f"# v2 git bundle\n@object-format=sha1\n{SHA} HEAD\n\n".encode(),
    ],
)
def test_malformed_headers_rejected(data: bytes) -> None:
    with pytest.raises(HermeticError):
        gitops.parse_bundle_header(data)


def test_sr4_read_header_refuses_symlink(tmp_path: Path) -> None:
    (tmp_path / "real").write_bytes(f"# v2 git bundle\n{SHA} HEAD\n\n".encode())
    (tmp_path / "v1.bundle").symlink_to(tmp_path / "real")
    assert gitops.read_bundle_header(tmp_path / "real").heads
    with pytest.raises(HermeticError):
        gitops.read_bundle_header(tmp_path / "v1.bundle")


def _mirror(tmp_path: Path) -> Path:
    gitops.init_mirror(tmp_path / "mirror.git")
    return tmp_path / "mirror.git"


def test_fr_ing_4_fetch_real_bundle(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "ws")
    head = git(repo, "rev-parse", "HEAD")
    git(repo, "bundle", "create", "-q", str(tmp_path / "b"), "HEAD")
    assert gitops.single_head(gitops.read_bundle_header(tmp_path / "b")) == head
    mirror = _mirror(tmp_path)
    gitops.fetch_bundle(mirror, tmp_path / "b", head, "refs/hermetic/demo/v1")
    refs = gitops.git([*gitops.mirror_args(mirror), "for-each-ref"]).stdout
    assert f"{head} commit\trefs/hermetic/demo/v1" in refs


def test_fr_ing_4_non_commit_head_rejected(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "ws")
    git(repo, "tag", "-a", "-m", "tag", "t1")
    git(repo, "bundle", "create", "-q", str(tmp_path / "b"), "t1")
    head = gitops.single_head(gitops.read_bundle_header(tmp_path / "b"))
    mirror = _mirror(tmp_path)
    with pytest.raises(HermeticError, match="not a commit"):
        gitops.fetch_bundle(mirror, tmp_path / "b", head, "refs/hermetic/demo/v1")
    assert gitops.git([*gitops.mirror_args(mirror), "for-each-ref"]).stdout == ""


def test_fr_ing_4_corrupt_pack_rejected(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "ws")
    head = git(repo, "rev-parse", "HEAD")
    git(repo, "bundle", "create", "-q", str(tmp_path / "b"), "HEAD")
    data = (tmp_path / "b").read_bytes()
    (tmp_path / "b").write_bytes(data[: len(data) // 2])
    with pytest.raises(HermeticError):
        gitops.fetch_bundle(_mirror(tmp_path), tmp_path / "b", head, "refs/hermetic/demo/v1")


def test_as_14_mirror_keeps_commit_after_agent_rewrites_history(tmp_path: Path) -> None:
    """AS-14 at the git level: the mirror is unaffected by the agent's repository."""
    repo = make_repo(tmp_path / "ws")
    (repo / "main.py").write_text("print('submitted')\n")
    head = commit_all(repo, "submitted")
    git(repo, "bundle", "create", "-q", str(tmp_path / "b"), "HEAD")
    mirror = _mirror(tmp_path)
    gitops.fetch_bundle(mirror, tmp_path / "b", head, "refs/hermetic/demo/v1")
    # The agent rewrites its history and destroys the submitted commit.
    git(repo, "reset", "-q", "--hard", "HEAD~1")
    git(repo, "reflog", "expire", "--expire=now", "--all")
    git(repo, "gc", "-q", "--prune=now")
    assert git(repo, "cat-file", "-t", head, check=False) == ""
    gitops.export_tree(gitops.mirror_args(mirror), head, tmp_path / "code")
    assert (tmp_path / "code" / "main.py").read_text() == "print('submitted')\n"

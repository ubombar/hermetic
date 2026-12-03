"""outputs.py: success rule and cleaning (README 4.6; FR-RUN-9, FR-RUN-10, SR-4)."""

import os
from pathlib import Path

import pytest

from hermetic.errors import HermeticError
from hermetic.fsutil import walk
from hermetic.manifest import Manifest, Output
from hermetic.outputs import clean, evaluate, succeeded


def _manifest(*outputs: str) -> Manifest:
    return Manifest(
        "d", "m", (), tuple(Output(o.removesuffix("/"), o.endswith("/")) for o in outputs)
    )


def _tree(root: Path) -> list[str]:
    return [rel for rel, _ in walk(root)]


@pytest.fixture
def out(tmp_path: Path) -> Path:
    path = tmp_path / "out"
    path.mkdir()
    return path


@pytest.fixture
def secret(tmp_path: Path) -> Path:
    """A host file outside the output directory that must never be touched."""
    path = tmp_path / "host_secret"
    path.write_text("secret")
    return path


def test_fr_run_9_all_outputs_present(out: Path) -> None:
    (out / "a.parquet").write_text("x")
    (out / "figures" / "sub").mkdir(parents=True)
    (out / "figures" / "sub" / "f.png").write_text("png")
    (out / "figures" / "g.png").write_text("png")
    (out / "nested" / "deep").mkdir(parents=True)
    (out / "nested" / "deep" / "r.csv").write_text("csv")
    report = evaluate(out, _manifest("a.parquet", "figures/", "nested/deep/r.csv"))
    assert report.complete and report.failure() is None
    assert report.present == ["a.parquet", "figures/", "nested/deep/r.csv"]
    assert report.files == ["a.parquet", "figures/g.png", "figures/sub/f.png", "nested/deep/r.csv"]
    assert report.undeclared == []
    assert succeeded(0, report)
    assert not succeeded(1, report)


def test_fr_run_9_empty_declared_directory_is_valid(out: Path) -> None:
    (out / "figures").mkdir()
    assert evaluate(out, _manifest("figures/")).complete


def test_fr_run_9_missing_output_fails(out: Path) -> None:
    (out / "a").write_text("x")
    report = evaluate(out, _manifest("a", "b", "dir/"))
    assert report.missing == ["b", "dir/"]
    assert not succeeded(0, report)
    assert report.failure() == "missing outputs: b, dir/"


def test_fr_run_9_wrong_type_is_invalid(out: Path) -> None:
    (out / "file_declared_as_dir").write_text("x")
    (out / "dir_declared_as_file").mkdir()
    report = evaluate(out, _manifest("file_declared_as_dir/", "dir_declared_as_file"))
    assert set(report.invalid) == {"file_declared_as_dir/", "dir_declared_as_file"}
    assert not succeeded(0, report)
    assert "invalid outputs" in (report.failure() or "")


def test_as_10_declared_symlink_output_fails_and_target_untouched(out: Path, secret: Path) -> None:
    """AS-10 / SR-4: a symlink declared as output is invalid; the link is never followed."""
    (out / "result.txt").symlink_to(secret)
    report = clean(out, _manifest("result.txt"))
    assert "result.txt" in report.invalid
    assert "symlink" in report.invalid["result.txt"]
    assert not succeeded(0, report)
    assert _tree(out) == []
    assert secret.read_text() == "secret"
    assert evaluate(out, _manifest("result.txt")).missing == ["result.txt"]


def test_sr4_symlink_inside_declared_directory_invalidates_it(out: Path, secret: Path) -> None:
    (out / "figures").mkdir()
    (out / "figures" / "ok.png").write_text("png")
    (out / "figures" / "leak").symlink_to(secret)
    report = clean(out, _manifest("figures/"))
    assert "figures/" in report.invalid
    assert "figures/leak" in report.invalid["figures/"]
    assert _tree(out) == []
    assert secret.read_text() == "secret"


def test_sr4_symlinked_directory_output_not_followed(out: Path, tmp_path: Path) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "keep.txt").write_text("keep")
    (out / "figures").symlink_to(elsewhere)
    report = clean(out, _manifest("figures/"))
    assert "figures/" in report.invalid
    assert not (out / "figures").is_symlink()
    assert (elsewhere / "keep.txt").read_text() == "keep"


def test_sr4_symlinked_parent_of_declared_file_not_followed(out: Path, tmp_path: Path) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "r.csv").write_text("x")
    (out / "nested").symlink_to(elsewhere)
    report = clean(out, _manifest("nested/r.csv"))
    assert report.missing == ["nested/r.csv"]
    assert report.undeclared == ["nested"]
    assert _tree(out) == []
    assert (elsewhere / "r.csv").exists()


def test_fr_run_10_clean_removes_undeclared_entries_and_special_files(out: Path) -> None:
    (out / "keep.txt").write_text("k")
    (out / "junk.txt").write_text("j")
    (out / "tmp" / "deep").mkdir(parents=True)
    (out / "tmp" / "deep" / "x").write_text("x")
    os.mkfifo(out / "pipe")
    (out / "dangling").symlink_to(out / "nowhere")
    (out / "figures").mkdir()
    (out / "figures" / "a.png").write_text("a")
    report = clean(out, _manifest("keep.txt", "figures/"))
    assert report.complete
    assert sorted(report.undeclared) == ["dangling", "junk.txt", "pipe", "tmp/"]
    assert _tree(out) == ["figures", "figures/a.png", "keep.txt"]


def test_fr_run_10_special_file_inside_declared_dir_invalid(out: Path) -> None:
    (out / "figures").mkdir()
    os.mkfifo(out / "figures" / "pipe")
    report = clean(out, _manifest("figures/"))
    assert "special file" in report.invalid["figures/"]
    assert _tree(out) == []


def test_fr_run_10_ancestor_directories_of_declared_files_kept(out: Path) -> None:
    (out / "a" / "b").mkdir(parents=True)
    (out / "a" / "b" / "c.txt").write_text("c")
    (out / "a" / "extra.txt").write_text("e")
    (out / "a" / "b" / "extra").mkdir()
    report = clean(out, _manifest("a/b/c.txt"))
    assert report.complete
    assert sorted(report.undeclared) == ["a/b/extra/", "a/extra.txt"]
    assert _tree(out) == ["a", "a/b", "a/b/c.txt"]


def test_fr_run_10_ancestor_that_is_a_file_is_undeclared(out: Path) -> None:
    (out / "a").write_text("not a dir")
    report = clean(out, _manifest("a/b.txt"))
    assert report.missing == ["a/b.txt"]
    assert report.undeclared == ["a"]
    assert _tree(out) == []


def test_clean_twice_is_stable(out: Path) -> None:
    (out / "a").write_text("a")
    (out / "b").write_text("b")
    clean(out, _manifest("a"))
    report = clean(out, _manifest("a"))
    assert report.complete and report.undeclared == []


def test_output_dir_must_be_real_directory(tmp_path: Path) -> None:
    with pytest.raises(HermeticError, match="does not exist"):
        evaluate(tmp_path / "missing", _manifest("a"))
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    with pytest.raises(HermeticError, match="not a directory"):
        evaluate(tmp_path / "link", _manifest("a"))

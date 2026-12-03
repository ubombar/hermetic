"""names.py: naming rule (README 4.1) and path validation (SR-3)."""

import pytest

from hermetic.errors import HermeticError
from hermetic.names import (
    format_version,
    is_task_name,
    is_version,
    parse_version,
    relpath_problem,
    validate_filename,
    validate_relpath,
    validate_task,
    validate_version,
)


@pytest.mark.parametrize("name", ["a", "rtt_study", "t1", "a_b_c_9", "x" * 48, "a__"])
def test_sr3_valid_task_names(name: str) -> None:
    assert validate_task(name) == name


@pytest.mark.parametrize(
    "name",
    ["", "1abc", "_abc", "Abc", "rtt-study", "rtt study", "x" * 49, "a/b", "..", "a.b", "é", 3],
)
def test_sr3_invalid_task_names(name: object) -> None:
    assert not is_task_name(name)  # type: ignore[arg-type]
    with pytest.raises(HermeticError):
        validate_task(name)  # type: ignore[arg-type]


@pytest.mark.parametrize("version", ["v1", "v9", "v10", "v123456"])
def test_sr3_valid_versions(version: str) -> None:
    assert validate_version(version) == version


@pytest.mark.parametrize(
    "version", ["v0", "v01", "v007", "1", "V1", "v", "v-1", "v1.0", " v1", "v1 ", "v1\n", "vv1"]
)
def test_sr3_versions_reject_leading_zeros_and_junk(version: str) -> None:
    assert not is_version(version)
    with pytest.raises(HermeticError):
        validate_version(version)


def test_parse_and_format_version_roundtrip() -> None:
    assert parse_version("v42") == 42
    assert format_version(42) == "v42"
    for bad in (0, -1, True):
        with pytest.raises(HermeticError):
            format_version(bad)
    with pytest.raises(HermeticError):
        parse_version("v042")


@pytest.mark.parametrize("path", ["a", "a/b.txt", "docs/notes.md", "tasks/t/artifacts/v2/x", ".x"])
def test_sr3_valid_relative_paths(path: str) -> None:
    assert validate_relpath(path) == path


@pytest.mark.parametrize(
    "path",
    ["", "/abs", "/", "..", "../x", "a/../b", "a/..", "a//b", "a/", "./a", "a/./b", "a\0b", None],
)
def test_sr3_path_traversal_and_malformed_paths_refused(path: object) -> None:
    assert relpath_problem(path) is not None
    with pytest.raises(HermeticError):
        validate_relpath(path)  # type: ignore[arg-type]


def test_trailing_slash_only_when_allowed() -> None:
    assert relpath_problem("figures/", allow_trailing_slash=True) is None
    assert relpath_problem("figures/", allow_trailing_slash=False) is not None
    assert relpath_problem("figures//", allow_trailing_slash=True) is not None
    assert relpath_problem("/", allow_trailing_slash=True) is not None
    assert relpath_problem("../", allow_trailing_slash=True) is not None


@pytest.mark.parametrize("name", ["", ".", "..", "a/b", "a\0"])
def test_sr3_invalid_file_names(name: str) -> None:
    with pytest.raises(HermeticError):
        validate_filename(name)


def test_valid_file_name() -> None:
    assert validate_filename("v1.bundle") == "v1.bundle"


@pytest.mark.parametrize(
    "path", ["a\nb", "a\tb", "a\rb", "x\x1b[31m", "a\x7fb", "data:raw", "a,b", "dir:ro/", "a/b,c"]
)
def test_sr3_control_characters_colons_and_commas_refused(path: str) -> None:
    assert relpath_problem(path, allow_trailing_slash=True) is not None


@pytest.mark.parametrize("name", ["a\nb", "a\x7f"])
def test_sr3_control_characters_refused_in_file_names(name: str) -> None:
    with pytest.raises(HermeticError):
        validate_filename(name)

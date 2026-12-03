import pytest

from hermetic.errors import HermeticError
from hermetic.names import is_task_name, split_rel_path, validate_task_name


@pytest.mark.parametrize("name", ["a", "demo", "ping_cleaning", "t2", "a" * 48])
def test_valid_task_names_sr1(name):
    assert validate_task_name(name) == name


@pytest.mark.parametrize(
    "name", ["", "Demo", "2demo", "_x", "a-b", "a b", "a" * 49, "../x", "a/b", "é", "a\n"]
)
def test_invalid_task_names_sr1(name):
    assert not is_task_name(name)
    with pytest.raises(HermeticError) as exc:
        validate_task_name(name)
    assert exc.value.hint and "snake_case" in exc.value.hint


def test_split_rel_path_accepts_relative_and_trailing_slash_sr1():
    assert split_rel_path("a/b.csv") == ["a", "b.csv"]
    assert split_rel_path("figures/") == ["figures"]


@pytest.mark.parametrize(
    "path", ["", "/etc/passwd", "a/../b", "..", "a//b", "./a", "a/./b", "a\x00b", "a\tb", "//x"]
)
def test_split_rel_path_refuses_unsafe_paths_sr1(path):
    with pytest.raises(HermeticError):
        split_rel_path(path)

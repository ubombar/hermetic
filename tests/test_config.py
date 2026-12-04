import pytest

from hermetic.config import Config, load_config, parse_config
from hermetic.errors import HermeticError


def test_empty_file_fr_conf_1():
    assert parse_config("") == Config()
    assert parse_config("# only comments\n") == Config()


def test_unknown_key_is_error_fr_conf_1():
    with pytest.raises(HermeticError, match="unknown keys: modle"):
        parse_config("modle: x\n")


@pytest.mark.parametrize("key", ["model: m\n", "allowed_domains: [a]\n"])
def test_retired_keys_are_errors_with_hint_fr_conf_1(key):
    with pytest.raises(HermeticError) as exc:
        parse_config(key)
    assert "no longer starts" in exc.value.hint


@pytest.mark.parametrize("text", ["- a\n", "a: [\n"])
def test_invalid_files_fr_conf_1(text):
    with pytest.raises(HermeticError):
        parse_config(text)


def test_template_parses_fr_conf_1(project):
    assert load_config(project.config_file) == Config()


def test_missing_file_has_hint(tmp_path):
    with pytest.raises(HermeticError) as exc:
        load_config(tmp_path / ".hermetic.yml")
    assert "hermetic init" in exc.value.hint

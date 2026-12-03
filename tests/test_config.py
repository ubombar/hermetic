import pytest

from hermetic.config import DEFAULT_DOMAINS, DEFAULT_MODEL, load_config, parse_config
from hermetic.errors import HermeticError


def test_defaults_fr_conf_1():
    config = parse_config("")
    assert config.model == DEFAULT_MODEL == "claude-opus-5-5"
    assert config.allowed_domains == list(DEFAULT_DOMAINS)
    assert list(DEFAULT_DOMAINS) == ["pypi.org", "files.pythonhosted.org", "github.com"]


def test_values_fr_conf_1():
    config = parse_config("model: m\nallowed_domains: [a.example, b.example]\n")
    assert config.model == "m"
    assert config.allowed_domains == ["a.example", "b.example"]


def test_unknown_key_is_error_fr_conf_1():
    with pytest.raises(HermeticError, match="unknown keys: modle"):
        parse_config("modle: x\n")


@pytest.mark.parametrize(
    "text", ["- a\n", "model: 3\n", "allowed_domains: x\n", "allowed_domains: [1]\n", "a: [\n"]
)
def test_invalid_values_fr_conf_1(text):
    with pytest.raises(HermeticError):
        parse_config(text)


def test_template_parses_to_defaults_fr_conf_1(project):
    config = load_config(project.config_file)
    assert config == parse_config("")


def test_missing_file_has_hint(tmp_path):
    with pytest.raises(HermeticError) as exc:
        load_config(tmp_path / ".hermetic.yml")
    assert "hermetic init" in exc.value.hint

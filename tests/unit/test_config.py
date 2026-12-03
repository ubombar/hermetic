"""config.py: `.hermetic.yml` (FR-CONF-1) and `.hermetic.secrets.env` (FR-CONF-2)."""

from pathlib import Path

import pytest

from hermetic.config import Config, claude_token, load_config, load_secrets, parse_config
from hermetic.errors import HermeticError
from hermetic.paths import Project

P = Path(".hermetic.yml")


def test_fr_conf_1_minimal_config() -> None:
    assert parse_config({"image": "hermetic-agent:dev"}, P) == Config("hermetic-agent:dev")


def test_fr_conf_1_full_config() -> None:
    data = {"image": "img:1", "run": {"cpus": 1.5, "memory": "16g"}}
    assert parse_config(data, P) == Config("img:1", 1.5, "16g")
    assert parse_config({"image": "i", "run": {"memory": 1024}}, P).memory == "1024"
    assert parse_config({"image": "i", "run": None}, P) == Config("i")


def test_fr_conf_1_init_template_is_valid(project: Project) -> None:
    assert load_config(project.config_file) == Config("hermetic-agent:dev")


@pytest.mark.parametrize(
    "data",
    [
        None,
        [],
        "image",
        {},
        {"image": ""},
        {"image": 3},
        {"image": "i", "run": []},
        {"image": "i", "run": {"cpus": 0}},
        {"image": "i", "run": {"cpus": -1}},
        {"image": "i", "run": {"cpus": "4"}},
        {"image": "i", "run": {"cpus": True}},
        {"image": "i", "run": {"memory": "lots"}},
        {"image": "i", "run": {"memory": "16gb"}},
        {"image": "i", "run": {"memory": 0}},
    ],
)
def test_fr_conf_1_invalid_values_rejected(data: object) -> None:
    with pytest.raises(HermeticError):
        parse_config(data, P)


def test_fr_conf_1_unknown_top_level_key_rejected() -> None:
    with pytest.raises(HermeticError, match=r"unknown key.*colour"):
        parse_config({"image": "i", "colour": "blue"}, P)


def test_fr_conf_1_unknown_run_key_rejected() -> None:
    with pytest.raises(HermeticError, match=r"unknown key.*timeout"):
        parse_config({"image": "i", "run": {"timeout": 5}}, P)


def test_fr_conf_2_token_in_config_rejected_with_hint() -> None:
    with pytest.raises(HermeticError) as e:
        parse_config({"image": "i", "CLAUDE_CODE_OAUTH_TOKEN": "sk-secret"}, P)
    assert e.value.hint and ".hermetic.secrets.env" in e.value.hint
    assert "sk-secret" not in e.value.message + (e.value.hint or "")


def test_load_config_missing_and_invalid_yaml(tmp_path: Path) -> None:
    with pytest.raises(HermeticError, match="not found"):
        load_config(tmp_path / ".hermetic.yml")
    (tmp_path / ".hermetic.yml").write_text("image: [unclosed\n")
    with pytest.raises(HermeticError, match="not valid YAML"):
        load_config(tmp_path / ".hermetic.yml")


def test_fr_conf_2_secrets_parsing(tmp_path: Path) -> None:
    path = tmp_path / ".hermetic.secrets.env"
    path.write_text('# comment\n\nCLAUDE_CODE_OAUTH_TOKEN="abc=def"\n')
    assert load_secrets(path) == {"CLAUDE_CODE_OAUTH_TOKEN": "abc=def"}
    assert claude_token(path) == "abc=def"


def test_fr_conf_2_init_template_has_empty_token(project: Project) -> None:
    assert load_secrets(project.secrets_file) == {"CLAUDE_CODE_OAUTH_TOKEN": ""}
    with pytest.raises(HermeticError, match="not set") as e:
        claude_token(project.secrets_file)
    assert e.value.hint and "claude setup-token" in e.value.hint


@pytest.mark.parametrize("text", ["just-a-token\n", "OTHER=1\n", "1BAD=x\n"])
def test_fr_conf_2_malformed_secrets_never_echo_values(tmp_path: Path, text: str) -> None:
    path = tmp_path / "s.env"
    path.write_text(text)
    with pytest.raises(HermeticError) as e:
        load_secrets(path)
    assert "just-a-token" not in e.value.message


def test_secrets_missing_file(tmp_path: Path) -> None:
    with pytest.raises(HermeticError, match="not found"):
        load_secrets(tmp_path / "nope.env")


def test_fr_conf_2_yaml_errors_do_not_echo_content(tmp_path: Path) -> None:
    path = tmp_path / ".hermetic.yml"
    path.write_text("image: x\ntoken: [sk-ant-SECRETVALUE\n")
    with pytest.raises(HermeticError) as e:
        load_config(path)
    assert "SECRETVALUE" not in e.value.message
    assert "line" in e.value.message and "column" in e.value.message


@pytest.mark.parametrize("cpus", [float("inf"), float("nan"), float("-inf")])
def test_fr_conf_1_cpus_must_be_finite(cpus: float) -> None:
    with pytest.raises(HermeticError, match="cpus"):
        parse_config({"image": "i", "run": {"cpus": cpus}}, P)


def test_fr_conf_2_export_prefix_accepted(tmp_path: Path) -> None:
    path = tmp_path / "s.env"
    path.write_text("export CLAUDE_CODE_OAUTH_TOKEN=tok\n")
    assert load_secrets(path) == {"CLAUDE_CODE_OAUTH_TOKEN": "tok"}

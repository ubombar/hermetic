"""Loading and validation of `.hermetic.yml` (FR-CONF-1)."""

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from hermetic.errors import HermeticError

DEFAULT_MODEL = "claude-opus-5-5"
DEFAULT_DOMAINS = ("pypi.org", "files.pythonhosted.org", "github.com")
KNOWN_KEYS = ("model", "allowed_domains")


@dataclass(frozen=True)
class Config:
    model: str = DEFAULT_MODEL
    allowed_domains: list[str] = field(default_factory=lambda: list(DEFAULT_DOMAINS))


def parse_config(text: str, source: str = ".hermetic.yml") -> Config:
    hint = f"fix {source}; supported keys: {', '.join(KNOWN_KEYS)}"
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise HermeticError(f"{source} is not valid YAML: {exc}", hint=hint) from exc
    if data is None:
        return Config()
    if not isinstance(data, dict):
        raise HermeticError(f"{source} must be a mapping of keys to values", hint=hint)
    unknown = sorted(str(k) for k in data if k not in KNOWN_KEYS)
    if unknown:
        raise HermeticError(f"{source} has unknown keys: {', '.join(unknown)}", hint=hint)
    model = data.get("model", DEFAULT_MODEL)
    if not isinstance(model, str) or not model.strip():
        raise HermeticError(f"{source}: 'model' must be a non-empty string", hint=hint)
    domains = data.get("allowed_domains", list(DEFAULT_DOMAINS))
    if domains is None:
        domains = []
    if not isinstance(domains, list) or not all(isinstance(d, str) and d for d in domains):
        raise HermeticError(f"{source}: 'allowed_domains' must be a list of domains", hint=hint)
    return Config(model=model.strip(), allowed_domains=list(domains))


def load_config(path: Path) -> Config:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise HermeticError(
            f"configuration file {path} is missing", hint="run 'hermetic init' to create it"
        ) from exc
    return parse_config(text, source=str(path))

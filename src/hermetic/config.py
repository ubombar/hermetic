"""Loading and validation of `.hermetic.yml` (FR-CONF-1).

The file marks the project root. It has no settings: Hermetic does not start Claude Code,
so the former `model` and `allowed_domains` keys are gone.
"""

from dataclasses import dataclass
from pathlib import Path

import yaml

from hermetic.errors import HermeticError

KNOWN_KEYS: tuple[str, ...] = ()
RETIRED_KEYS = ("model", "allowed_domains")


@dataclass(frozen=True)
class Config:
    pass


def parse_config(text: str, source: str = ".hermetic.yml") -> Config:
    hint = f"fix {source}; it has no settings, so it may hold only comments"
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
        retired = [k for k in unknown if k in RETIRED_KEYS]
        if retired:
            hint = (
                f"remove {', '.join(retired)} from {source}: "
                "Hermetic no longer starts Claude Code sessions"
            )
        raise HermeticError(f"{source} has unknown keys: {', '.join(unknown)}", hint=hint)
    return Config()


def load_config(path: Path) -> Config:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise HermeticError(
            f"configuration file {path} is missing", hint="run 'hermetic init' to create it"
        ) from exc
    return parse_config(text, source=str(path))

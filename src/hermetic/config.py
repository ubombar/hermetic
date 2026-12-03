"""Loading and validation of `.hermetic.yml` and `.hermetic.secrets.env` (FR-CONF-1, FR-CONF-2)."""

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from hermetic.errors import HermeticError
from hermetic.fsutil import read_text_nofollow, read_yaml

TOKEN_KEY = "CLAUDE_CODE_OAUTH_TOKEN"  # noqa: S105 (a key name, not a secret)
_TOP_KEYS = ("image", "run")
_RUN_KEYS = ("cpus", "memory")
_SECRET_KEYS = (TOKEN_KEY,)
_MEMORY_RE = re.compile(r"[1-9][0-9]*[bkmgBKMG]?")
_ENV_KEY_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


@dataclass(frozen=True)
class Config:
    """Validated contents of `.hermetic.yml`."""

    image: str
    cpus: float | None = None
    memory: str | None = None


def _looks_secret(key: str) -> bool:
    return any(word in key.lower() for word in ("token", "secret", "password", "key"))


def _reject_unknown(
    keys: Iterable[object], allowed: tuple[str, ...], where: str, path: Path
) -> None:
    unknown = [str(k) for k in keys if k not in allowed]
    if not unknown:
        return
    hint = f"allowed keys in {where}: {', '.join(allowed)}"
    if any(_looks_secret(k) for k in unknown):
        hint += f"; secrets belong in .hermetic.secrets.env ({TOKEN_KEY}), never in {path.name}"
    raise HermeticError(f"{path}: unknown key(s) in {where}: {', '.join(unknown)}", hint=hint)


def parse_config(data: object, path: Path) -> Config:
    """Validate already-parsed YAML `data` from `path`."""
    if not isinstance(data, dict):
        raise HermeticError(
            f"{path}: expected a mapping with at least the key 'image'",
            hint="see the comments written by 'hermetic init'",
        )
    _reject_unknown(data.keys(), _TOP_KEYS, "the top level", path)
    image = data.get("image")
    if not isinstance(image, str) or not image.strip():
        raise HermeticError(
            f"{path}: 'image' is required and must be a non-empty string",
            hint="set it to the tag of the locally built image, e.g. hermetic-agent:dev",
        )
    run = data.get("run")
    if run is None:
        run = {}
    if not isinstance(run, dict):
        raise HermeticError(f"{path}: 'run' must be a mapping with optional 'cpus' and 'memory'")
    _reject_unknown(run.keys(), _RUN_KEYS, "'run'", path)
    cpus = run.get("cpus")
    if cpus is not None and (
        isinstance(cpus, bool)
        or not isinstance(cpus, int | float)
        or not math.isfinite(cpus)
        or cpus <= 0
    ):
        raise HermeticError(f"{path}: 'run.cpus' must be a positive number, e.g. 4 or 1.5")
    memory = run.get("memory")
    if memory is not None:
        if isinstance(memory, int) and not isinstance(memory, bool):
            memory = str(memory)
        if not isinstance(memory, str) or not _MEMORY_RE.fullmatch(memory):
            raise HermeticError(
                f"{path}: 'run.memory' must be a size such as 16g, 512m or 1073741824"
            )
    return Config(image=image.strip(), cpus=cpus, memory=memory)


def load_config(path: Path) -> Config:
    """Load and validate `.hermetic.yml`."""
    if not Path(path).is_file():
        raise HermeticError(f"{path} not found", hint="run 'hermetic init' in the project root")
    return parse_config(read_yaml(path), Path(path))


def parse_secrets(text: str, path: Path) -> dict[str, str]:
    """Parse `KEY=VALUE` lines, skipping blanks and `#` comments. Values are never echoed."""
    secrets: dict[str, str] = {}
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        line = line.removeprefix("export ").lstrip()
        key, sep, value = line.partition("=")
        key = key.strip()
        if not sep or not _ENV_KEY_RE.fullmatch(key):
            raise HermeticError(
                f"{path}, line {number}: expected KEY=VALUE", hint=f"e.g. {TOKEN_KEY}=<token>"
            )
        if key not in _SECRET_KEYS:
            raise HermeticError(
                f"{path}, line {number}: unknown key {key}",
                hint=f"allowed keys: {', '.join(_SECRET_KEYS)}",
            )
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        secrets[key] = value
    return secrets


def load_secrets(path: Path) -> dict[str, str]:
    """Load `.hermetic.secrets.env`, the only source of secrets (FR-CONF-2)."""
    if not Path(path).is_file():
        raise HermeticError(f"{path} not found", hint="run 'hermetic init' in the project root")
    return parse_secrets(read_text_nofollow(path), Path(path))


def claude_token(path: Path) -> str:
    """Return the Claude Code token from the secrets file, or raise if it is not set."""
    token = load_secrets(path).get(TOKEN_KEY, "")
    if not token:
        raise HermeticError(
            f"{TOKEN_KEY} is not set in {path}",
            hint="create a token with 'claude setup-token' and put it in that file",
        )
    return token

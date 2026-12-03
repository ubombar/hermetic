"""Parsing and validation of a workspace's `manifest.yml` (README 4.7, FR-RUN-2, SR-1)."""

from dataclasses import dataclass
from pathlib import Path

import yaml

from hermetic.errors import HermeticError
from hermetic.names import is_task_name, split_rel_path

KNOWN_KEYS = ("description", "methodology", "inputs", "outputs")
HINT = "see the manifest format in the workspace's CLAUDE.md (README 4.7)"


@dataclass(frozen=True)
class Output:
    path: str  # without a trailing '/'
    is_dir: bool


@dataclass(frozen=True)
class Input:
    path: str  # as declared, without a trailing '/'
    kind: str  # "docs" or "task"
    task: str | None  # the shared task, for kind "task"
    rest: str  # the path below `.docs/` or `.tasks/<task>/`


@dataclass(frozen=True)
class Manifest:
    description: str
    methodology: str
    inputs: list[Input]
    outputs: list[Output]


def _text(data: dict, key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise HermeticError(f"manifest: '{key}' is required and must be non-empty text", HINT)
    return value.strip()


def _string_list(data: dict, key: str) -> list[str]:
    value = data.get(key)
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise HermeticError(f"manifest: '{key}' must be a list of paths", HINT)
    return value


def _check_no_overlap(paths: list[str], what: str) -> None:
    ordered = sorted(paths)
    for a, b in zip(ordered, ordered[1:], strict=False):
        if a == b or b.startswith(a + "/"):
            raise HermeticError(
                f"manifest: {what}s {a!r} and {b!r} overlap",
                hint=f"declare each {what} once and not inside another declared {what}",
            )


def parse_input(path: str) -> Input:
    parts = split_rel_path(path, "input")
    clean = "/".join(parts)
    hint = "inputs are paths under '.docs/' or '.tasks/<task>/', e.g. '.tasks/demo/artifacts/x.csv'"
    if parts[0] == ".docs" and len(parts) >= 2:
        return Input(clean, "docs", None, "/".join(parts[1:]))
    if parts[0] == ".tasks" and len(parts) >= 3 and is_task_name(parts[1]):
        return Input(clean, "task", parts[1], "/".join(parts[2:]))
    raise HermeticError(f"manifest: invalid input {path!r}", hint=hint)


def parse_output(path: str) -> Output:
    parts = split_rel_path(path, "output")
    return Output("/".join(parts), path.endswith("/"))


def parse_manifest(text: str) -> Manifest:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise HermeticError(f"manifest.yml is not valid YAML: {exc}", HINT) from exc
    if not isinstance(data, dict):
        raise HermeticError("manifest.yml must be a mapping", HINT)
    unknown = sorted(str(k) for k in data if k not in KNOWN_KEYS)
    if unknown:
        raise HermeticError(
            f"manifest: unknown keys: {', '.join(unknown)}",
            hint=f"allowed keys: {', '.join(KNOWN_KEYS)}",
        )
    description = _text(data, "description")
    methodology = _text(data, "methodology")
    inputs = [parse_input(p) for p in _string_list(data, "inputs")]
    outputs = [parse_output(p) for p in _string_list(data, "outputs")]
    if not outputs:
        raise HermeticError("manifest: at least one output is required", HINT)
    _check_no_overlap([i.path for i in inputs], "input")
    _check_no_overlap([o.path for o in outputs], "output")
    return Manifest(description, methodology, inputs, outputs)


def load_manifest(path: Path) -> Manifest:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise HermeticError(f"{path} is missing", HINT) from exc
    return parse_manifest(text)

"""Parsing and validation of `manifest.yml` (README 4.8)."""

from dataclasses import dataclass
from pathlib import Path

import yaml

from hermetic.errors import HermeticError
from hermetic.fsutil import read_text_nofollow
from hermetic.names import relpath_problem

MANIFEST_NAME = "manifest.yml"
_KEYS = ("description", "methodology", "inputs", "outputs")


@dataclass(frozen=True)
class Output:
    """A declared output: a file, or a directory when declared with a trailing '/'."""

    path: str
    is_dir: bool

    def __str__(self) -> str:
        return self.path + "/" if self.is_dir else self.path


@dataclass(frozen=True)
class Manifest:
    """A validated manifest."""

    description: str
    methodology: str
    inputs: tuple[str, ...]
    outputs: tuple[Output, ...]


def _nested(a: str, b: str) -> bool:
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def _text_problem(data: dict[object, object], key: str) -> str | None:
    value = data.get(key)
    if value is None:
        return f"'{key}' is required"
    if not isinstance(value, str) or not value.strip():
        return f"'{key}' must be a non-empty string"
    return None


def _paths(data: dict[object, object], key: str, problems: list[str]) -> list[str]:
    value = data.get(key)
    if value is None:
        return []
    if not isinstance(value, list):
        problems.append(f"'{key}' must be a list of paths")
        return []
    good: list[str] = []
    for item in value:
        problem = relpath_problem(item, allow_trailing_slash=True)
        if problem is not None:
            problems.append(f"{key}: {item!r} {problem}")
        elif item in good:
            problems.append(f"{key}: {item!r} is listed twice")
        else:
            good.append(item)
    return good


def validate(data: object) -> tuple[Manifest | None, list[str]]:
    """Validate parsed YAML; return the manifest (None if invalid) and the list of problems."""
    if not isinstance(data, dict):
        return None, ["manifest.yml must be a mapping with description, methodology, outputs"]
    problems = [f"unknown key {k!r} (allowed: {', '.join(_KEYS)})" for k in data if k not in _KEYS]
    problems += [p for k in ("description", "methodology") if (p := _text_problem(data, k))]
    inputs = [p.removesuffix("/") for p in _paths(data, "inputs", problems)]
    for i, a in enumerate(inputs):
        if a in inputs[:i]:
            problems.append(f"inputs: {a!r} is listed twice")
    raw_outputs = _paths(data, "outputs", problems)
    if data.get("outputs") in (None, []):
        problems.append("'outputs' is required and must list at least one path")
    outputs = [Output(p.removesuffix("/"), p.endswith("/")) for p in raw_outputs]
    for i, a in enumerate(outputs):
        for b in outputs[:i]:
            if _nested(a.path, b.path):
                problems.append(f"outputs: {str(a)!r} overlaps {str(b)!r}")
    if problems:
        return None, problems
    manifest = Manifest(
        description=data["description"].strip(),
        methodology=data["methodology"].strip(),
        inputs=tuple(inputs),
        outputs=tuple(outputs),
    )
    return manifest, []


def parse_text(text: str) -> tuple[Manifest | None, list[str]]:
    """Parse and validate manifest YAML text."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        return None, [f"manifest.yml is not valid YAML: {e}"]
    return validate(data)


def load(path: Path) -> Manifest:
    """Load a manifest file (never following a symlink) or raise listing every problem."""
    manifest, problems = parse_text(read_text_nofollow(path))
    if manifest is None:
        raise HermeticError(
            f"invalid {path}:\n  - " + "\n  - ".join(problems),
            hint="fix manifest.yml as described in README section 4.8",
        )
    return manifest

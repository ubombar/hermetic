"""Reading and writing a task's `meta.yml` (README 6.2); statuses and transitions."""

from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from hermetic.errors import HermeticError
from hermetic.fsutil import atomic_write_text

WORKING = "working"
READY = "ready"
FAILED = "failed"
ACCEPTED = "accepted"
REJECTED = "rejected"
STATUSES = (WORKING, READY, FAILED, ACCEPTED, REJECTED)
FINAL = frozenset({FAILED, ACCEPTED, REJECTED})

# Statuses from which each command may act (README 4.5).
ALLOWED_FROM: dict[str, frozenset[str]] = {
    "run": frozenset({WORKING, READY}),
    "fail": frozenset({WORKING, READY}),
    "start": frozenset({WORKING, READY}),
    "accept": frozenset({READY}),
    "reject": frozenset({READY}),
    "share": frozenset({ACCEPTED}),
    "unshare": frozenset({ACCEPTED}),
}


def now_utc() -> str:
    """The current time in UTC, ISO 8601, seconds precision."""
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


@dataclass
class Meta:
    task: str
    created: str
    status: str = WORKING
    shared: bool | None = None
    reason: str | None = None
    decided: str | None = None
    description: str | None = None
    methodology: str | None = None
    run: dict[str, Any] | None = None

    @property
    def frozen(self) -> bool:
        return self.status in FINAL

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v is not None}


def check_transition(meta: Meta, command: str) -> None:
    """Raise unless `command` may act on a task with this status."""
    allowed = ALLOWED_FROM[command]
    if meta.status in allowed:
        return
    if meta.status in FINAL and command not in ("share", "unshare"):
        hint = f"task {meta.task!r} is final ({meta.status}) and frozen; create a new task instead"
    else:
        hint = f"'{command}' needs status {' or '.join(sorted(allowed))}"
    final = " (final)" if meta.status in FINAL else ""
    raise HermeticError(
        f"cannot {command} task {meta.task!r}: its status is {meta.status}{final}", hint
    )


def dump_meta(meta: Meta) -> str:
    return yaml.safe_dump(meta.to_dict(), sort_keys=False, allow_unicode=True)


def parse_meta(text: str, source: str = "meta.yml") -> Meta:
    data = yaml.safe_load(text)
    if not isinstance(data, dict) or "task" not in data or "created" not in data:
        raise HermeticError(f"{source} is damaged", hint="restore it from a backup")
    fields = Meta.__dataclass_fields__
    meta = Meta(**{k: v for k, v in data.items() if k in fields})
    if meta.status not in STATUSES:
        raise HermeticError(f"{source}: unknown status {meta.status!r}", hint="restore it")
    return meta


def read_meta(path: Path) -> Meta:
    return parse_meta(path.read_text(encoding="utf-8"), source=str(path))


def write_meta(path: Path, meta: Meta) -> None:
    atomic_write_text(path, dump_meta(meta))

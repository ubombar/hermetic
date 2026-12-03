"""Submission state: `status.yml` and the state directories (README 4.6, 6.5; DESIGN 10.2)."""

import datetime as dt
import re
import stat
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from hermetic.errors import HermeticError
from hermetic.fsutil import fsync_dir, read_yaml, write_yaml
from hermetic.names import is_task_name, is_version, parse_version, validate_task, validate_version
from hermetic.paths import STATES, Project, SubmissionPaths

RUN_STATUSES = ("not_run", "running", "succeeded", "failed")
_COMMIT_RE = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_TIME_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
_TIME_FIELDS = ("submitted", "started", "decided")


def utc_now() -> str:
    """The current UTC time in ISO 8601 with a `Z` suffix, to the second."""
    return dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc_stamp() -> str:
    """The current UTC time as `YYYYMMDDTHHMMSSZ`, for file names."""
    return dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%SZ")


def _time_value(value: object, key: str, path: Path) -> str | None:
    """Accept a `...Z` string or the datetime PyYAML makes of an unquoted timestamp."""
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        if value.tzinfo is not None:
            value = value.astimezone(dt.UTC).replace(tzinfo=None)
        return value.strftime("%Y-%m-%dT%H:%M:%SZ")
    if isinstance(value, str) and _TIME_RE.fullmatch(value):
        return value
    raise HermeticError(f"{path}: '{key}' must be a UTC time like 2026-12-03T10:15:00Z")


@dataclass(frozen=True)
class Status:
    """Contents of `status.yml`."""

    task: str
    version: str
    commit: str
    submitted: str
    run_status: str = "not_run"
    started: str | None = None
    reason: str | None = None
    decided: str | None = None

    def with_changes(self, **changes: str | None) -> "Status":
        """Return a copy with some fields changed."""
        return replace(self, **changes)  # type: ignore[arg-type]


def parse_status(data: object, path: Path) -> Status:
    """Validate parsed `status.yml` data."""
    if not isinstance(data, dict):
        raise HermeticError(f"{path}: expected a mapping")
    fields = Status.__dataclass_fields__
    unknown = [str(k) for k in data if k not in fields]
    if unknown:
        raise HermeticError(f"{path}: unknown key(s): {', '.join(unknown)}")
    missing = [k for k in ("task", "version", "commit", "submitted") if data.get(k) is None]
    if missing:
        raise HermeticError(f"{path}: missing key(s): {', '.join(missing)}")
    if not is_task_name(data["task"]):
        raise HermeticError(f"{path}: invalid task {data['task']!r}")
    if not is_version(data["version"]):
        raise HermeticError(f"{path}: invalid version {data['version']!r}")
    if not isinstance(data["commit"], str) or not _COMMIT_RE.fullmatch(data["commit"]):
        raise HermeticError(f"{path}: invalid commit {data['commit']!r}")
    run_status = data.get("run_status", "not_run")
    if run_status not in RUN_STATUSES:
        raise HermeticError(f"{path}: invalid run_status {run_status!r}")
    reason = data.get("reason")
    if reason is not None and not isinstance(reason, str):
        raise HermeticError(f"{path}: 'reason' must be text")
    times = {k: _time_value(data.get(k), k, path) for k in _TIME_FIELDS}
    return Status(
        task=data["task"],
        version=data["version"],
        commit=data["commit"],
        run_status=run_status,
        reason=reason,
        **times,  # type: ignore[arg-type]
    )


def read_status(path: Path) -> Status:
    """Read and validate a `status.yml` file."""
    return parse_status(read_yaml(path), Path(path))


def write_status(path: Path, status: Status) -> None:
    """Write `status.yml` atomically, fields in the order of DESIGN 10.2."""
    write_yaml(path, asdict(status))


@dataclass(frozen=True)
class Submission:
    """A submission directory in one of the state directories."""

    task: str
    version: str
    state: str
    paths: SubmissionPaths

    @property
    def number(self) -> int:
        return parse_version(self.version)

    def status(self) -> Status:
        """Read this submission's `status.yml`."""
        return read_status(self.paths.status)


def _is_real_dir(path: Path) -> bool:
    try:
        return stat.S_ISDIR(path.lstat().st_mode)
    except FileNotFoundError:
        return False


def find(project: Project, task: str, version: str) -> Submission | None:
    """Locate `task`/`version` in `waiting`, `accepted` or `rejected`, or return None."""
    validate_task(task)
    validate_version(version)
    found = [
        Submission(task, version, state, project.submission(task, state, version))
        for state in STATES
        if _is_real_dir(project.submission(task, state, version).root)
    ]
    if len(found) > 1:
        raise HermeticError(
            f"{task} {version} exists in more than one state: " + ", ".join(s.state for s in found),
            hint="keep only one copy under .hermetic/tasks/<task>/runs/",
        )
    return found[0] if found else None


def get(project: Project, task: str, version: str, *, state: str | None = None) -> Submission:
    """Like `find`, but raise if the submission does not exist or is not in `state`."""
    if not project.task_dir(task).is_dir():
        raise HermeticError(f"no task named {task}", hint="list tasks with 'hermetic task ps -a'")
    submission = find(project, task, version)
    if submission is None:
        raise HermeticError(
            f"no submission {task} {version}", hint="list submissions with 'hermetic sub ps -a'"
        )
    if state is not None and submission.state != state:
        raise HermeticError(f"{task} {version} is {submission.state}, not {state}")
    return submission


def move(project: Project, submission: Submission, state: str) -> Submission:
    """Move a waiting submission to `accepted` or `rejected` with a single rename (FR-REV-7)."""
    if submission.state != "waiting":
        raise HermeticError(
            f"{submission.task} {submission.version} is {submission.state}; "
            "accepted and rejected submissions never change state"
        )
    if state not in ("accepted", "rejected"):
        raise HermeticError(f"cannot move a submission to {state!r}")
    target = project.submission(submission.task, state, submission.version)
    if target.root.exists() or target.root.is_symlink():
        raise HermeticError(f"cannot move {submission.paths.root}: {target.root} already exists")
    target.root.parent.mkdir(parents=True, exist_ok=True)
    try:
        submission.paths.root.rename(target.root)
    except FileNotFoundError as e:
        raise HermeticError(
            f"cannot move {submission.task} {submission.version}: "
            f"{submission.paths.root} no longer exists"
        ) from e
    fsync_dir(target.root.parent)
    fsync_dir(submission.paths.root.parent)
    return Submission(submission.task, submission.version, state, target)


def list_tasks(project: Project) -> list[str]:
    """Names of all tasks (directories under `.hermetic/tasks/` with valid names), sorted."""
    if not project.tasks_dir.is_dir():
        return []
    return sorted(
        p.name for p in project.tasks_dir.iterdir() if is_task_name(p.name) and p.is_dir()
    )


def list_task(project: Project, task: str, states: tuple[str, ...] = STATES) -> list[Submission]:
    """Submissions of `task` in `states`, sorted by version number.

    Only directories named `v<N>` count; temporary and `invalid_*` entries are skipped.
    """
    result = []
    for state in states:
        root = project.state_root(task, state)
        if not root.is_dir():
            continue
        for entry in root.iterdir():
            if is_version(entry.name) and _is_real_dir(entry):
                paths = project.submission(task, state, entry.name)
                result.append(Submission(task, entry.name, state, paths))
    return sorted(result, key=lambda s: s.number)


def list_all(project: Project, states: tuple[str, ...] = STATES) -> list[Submission]:
    """Submissions of every task in `states`, sorted by task then version."""
    return [s for task in list_tasks(project) for s in list_task(project, task, states)]

"""Ingest of submitted bundles (README 4.7, DESIGN 5, FR-ING-*) and its recovery (DESIGN 7.4).

The drop file is never trusted as a file: its bytes are copied (no-follow, regular files
only) into a new host-created file in `runs/waiting/v<N>.tmp/`, and only that copy is
verified, fetched and kept, so a hard link or an open descriptor held by the agent cannot
change it afterwards. Ingest never reads a task's workspace (FR-ING-7).

A bad bundle is rejected; a failure on the host side (broken mirror, full disk, stale git
lock) leaves the drop file in place and is reported as an error to retry later.
"""

import contextlib
import os
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path

from hermetic import gitops, state
from hermetic.errors import HermeticError
from hermetic.fsutil import atomic_write_text, delete_tree, fsync_dir
from hermetic.names import format_version
from hermetic.paths import Project

MAX_BUNDLE_BYTES = 2 * 1024**3
BUNDLE_RE = re.compile(r"v([1-9][0-9]*)\.bundle")
_TMP_RE = re.compile(r"(v[1-9][0-9]*)\.tmp")
_INVALID_TMP_RE = re.compile(r"\.(invalid_.+_(v[1-9][0-9]*))\.tmp")
_CHUNK = 1024 * 1024
_READ_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
_CREATE_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC


class BadBundle(HermeticError):
    """The submitted file is not an acceptable bundle; it is rejected."""


@dataclass
class IngestReport:
    """What ingest did; `errors` are failures that left a drop file in place."""

    ingested: list[tuple[str, str]] = field(default_factory=list)
    rejected: list[tuple[str, str, str]] = field(default_factory=list)  # task, file, reason
    errors: list[str] = field(default_factory=list)


def mirror_ref(task: str, version: str) -> str:
    """The mirror ref that keeps a submission's commit (README 4.7)."""
    return f"refs/hermetic/{task}/{version}"


def _drop_entries(project: Project, task: str) -> list[tuple[int, Path]]:
    drop = project.drop_dir(task)
    try:
        entries = list(drop.iterdir())
    except (FileNotFoundError, NotADirectoryError):
        return []
    found = []
    for entry in entries:
        match = BUNDLE_RE.fullmatch(entry.name)
        if match is None:
            continue  # temporary files and anything else (FR-ING-2)
        try:
            if not stat.S_ISREG(entry.lstat().st_mode):
                continue  # symlinks, directories, special files
        except FileNotFoundError:
            continue
        found.append((int(match.group(1)), entry))
    return sorted(found)


def _invalid_dir(project: Project, task: str, version: str) -> Path:
    stamp = state.utc_stamp()
    target = project.invalid_dir(task, stamp, version)
    counter = 1
    while target.exists() or target.is_symlink():
        target = project.invalid_dir(task, f"{stamp}-{counter}", version)
        counter += 1
    return target


def _publish_invalid(tmp: Path, target: Path) -> Path:
    tmp.rename(target)
    fsync_dir(target.parent)
    return target


def reject_file(project: Project, task: str, version: str, path: Path, reason: str) -> Path:
    """Move `path` to `runs/rejected/invalid_<timestamp>_v<N>/` with `reason.txt` (FR-ING-6).

    The directory is built as `.invalid_..._v<N>.tmp` and renamed into place.
    """
    target = _invalid_dir(project, task, version)
    tmp = target.with_name(f".{target.name}.tmp")
    delete_tree(tmp)
    tmp.mkdir(parents=True)
    fsync_dir(tmp.parent)
    path.rename(tmp / f"{version}.bundle")
    fsync_dir(path.parent)
    atomic_write_text(tmp / "reason.txt", reason.strip().replace("\n", " ") + "\n")
    return _publish_invalid(tmp, target)


def _copy_drop_file(drop_file: Path, target: Path) -> bool:
    """Copy the drop file's bytes into the new file `target`; False if it is not a regular
    file any more (it is then ignored, FR-ING-2). Raises `BadBundle` if it is too large."""
    try:
        src = os.open(drop_file, _READ_FLAGS)
    except OSError:
        return False
    try:
        if not stat.S_ISREG(os.fstat(src).st_mode):
            return False
        dst = os.open(target, _CREATE_FLAGS, 0o644)
        with os.fdopen(dst, "wb") as out:
            copied = 0
            while chunk := os.read(src, _CHUNK):
                copied += len(chunk)
                if copied > MAX_BUNDLE_BYTES:
                    raise BadBundle(f"bundle is larger than {MAX_BUNDLE_BYTES} bytes")
                out.write(chunk)
            out.flush()
            os.fsync(out.fileno())
        return True
    finally:
        os.close(src)


def _verify_and_fetch(project: Project, task: str, version: str, bundle: Path) -> str:
    try:
        head = gitops.single_head(gitops.read_bundle_header(bundle))
    except HermeticError as e:
        raise BadBundle(e.message) from e
    try:
        gitops.fetch_bundle(project.mirror, bundle, head, mirror_ref(task, version))
    except gitops.HostGitError:
        raise
    except HermeticError as e:
        raise BadBundle(e.message) from e
    return head


def _reject(
    project: Project, task: str, version: str, path: Path, reason: str, report: IngestReport
) -> None:
    try:
        reject_file(project, task, version, path, reason)
        report.rejected.append((task, f"{version}.bundle", reason))
    except (HermeticError, OSError) as e:
        report.errors.append(f"{task}/{version}.bundle: cannot reject ({e}); left at {path}")


def _ingest_one(project: Project, task: str, version: str, drop_file: Path) -> None:
    """Ingest one drop file: copy, verify, fetch, publish as `waiting/v<N>`.

    A bad bundle is rejected (its host copy goes to `invalid_*`, the drop file is removed).
    Host-side failures raise, leaving the drop file in place.
    """
    tmp = project.waiting_tmp(task, version)
    tmp.mkdir()
    fsync_dir(tmp.parent)
    bundle = tmp / "bundle"
    try:
        if not _copy_drop_file(drop_file, bundle):
            delete_tree(tmp)  # no longer a regular file: ignored (FR-ING-2)
            return
        head = _verify_and_fetch(project, task, version, bundle)
    except BadBundle as e:
        with contextlib.suppress(HermeticError):
            gitops.delete_ref(project.mirror, mirror_ref(task, version))
        if not bundle.exists():
            drop_file.rename(bundle)
        reject_file(project, task, version, bundle, e.message)
        drop_file.unlink(missing_ok=True)
        fsync_dir(drop_file.parent)
        delete_tree(tmp)
        raise
    except BaseException:
        delete_tree(tmp)
        raise
    drop_file.unlink()
    fsync_dir(drop_file.parent)
    status = state.Status(task=task, version=version, commit=head, submitted=state.utc_now())
    state.write_status(tmp / "status.yml", status)
    fsync_dir(tmp)
    tmp.rename(project.submission(task, "waiting", version).root)
    fsync_dir(tmp.parent)


def ingest_task(project: Project, task: str, report: IngestReport) -> None:
    """Ingest every drop file of `task`; one bad file never stops the others."""
    for number, drop_file in _drop_entries(project, task):
        version = format_version(number)
        try:
            if state.find(project, task, version) is not None:
                _reject(project, task, version, drop_file, "duplicate version", report)
                continue
            _ingest_one(project, task, version, drop_file)
        except BadBundle as e:
            report.rejected.append((task, f"{version}.bundle", e.message))
        except (HermeticError, OSError) as e:
            report.errors.append(f"{task}/{drop_file.name}: {e}; left in place, will retry")
        else:
            if state.find(project, task, version) is not None:
                report.ingested.append((task, version))


def run(project: Project) -> IngestReport:
    """Ingest new submissions of every task, in task then version order (FR-ING-1)."""
    report = IngestReport()
    for task in state.list_tasks(project):
        ingest_task(project, task, report)
    return report


# Recovery (DESIGN 7.4) ----------------------------------------------------------------------


def recover(project: Project) -> list[str]:
    """Complete or undo interrupted ingests and rejections.

    Handles `runs/waiting/v<N>.tmp/` and `runs/rejected/.invalid_*_v<N>.tmp/`. Returns one
    message per action; failures become messages starting with "warning:" and never stop
    the recovery of other entries.
    """
    messages = []
    for task in state.list_tasks(project):
        for root, pattern, handler in (
            (project.state_root(task, "waiting"), _TMP_RE, _recover_waiting_tmp),
            (project.state_root(task, "rejected"), _INVALID_TMP_RE, _recover_invalid_tmp),
        ):
            try:
                entries = sorted(root.iterdir())
            except (FileNotFoundError, NotADirectoryError):
                continue
            for entry in entries:
                match = pattern.fullmatch(entry.name)
                if match is None or entry.is_symlink() or not entry.is_dir():
                    continue
                try:
                    messages.append(handler(project, task, match, entry))
                except (HermeticError, OSError) as e:
                    messages.append(f"warning: {task}: cannot recover {entry.name}: {e}")
    return messages


def _recover_waiting_tmp(project: Project, task: str, match: re.Match[str], tmp: Path) -> str:
    version = match.group(1)
    status_file = tmp / "status.yml"
    status_ok = status_file.is_file() and not status_file.is_symlink()
    if status_ok and state.find(project, task, version) is None:
        tmp.rename(project.submission(task, "waiting", version).root)
        fsync_dir(tmp.parent)
        return f"{task} {version}: completed interrupted ingest"
    with contextlib.suppress(HermeticError):
        gitops.delete_ref(project.mirror, mirror_ref(task, version))
    bundle = tmp / "bundle"
    drop_file = project.drop_entry(task, f"{version}.bundle")
    present = drop_file.exists() or drop_file.is_symlink()
    if bundle.is_file() and not bundle.is_symlink() and not present:
        bundle.rename(drop_file)  # the original was already removed; ingest it again
        fsync_dir(drop_file.parent)
    delete_tree(tmp)
    fsync_dir(tmp.parent)
    return f"{task} {version}: undid interrupted ingest"


def _recover_invalid_tmp(project: Project, task: str, match: re.Match[str], tmp: Path) -> str:
    name, version = match.group(1), match.group(2)
    reason = tmp / "reason.txt"
    if not (reason.is_file() and not reason.is_symlink()):
        atomic_write_text(reason, "interrupted during rejection\n")
    target = tmp.parent / name
    if target.exists() or target.is_symlink():
        target = _invalid_dir(project, task, version)
    _publish_invalid(tmp, target)
    return f"{task} {version}: completed interrupted rejection as {target.name}"

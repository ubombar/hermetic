"""The run (README 4.6, DESIGN 4, FR-RUN-1 to FR-RUN-10)."""

import os
import platform
import re
import signal
import stat
import subprocess
import tempfile
import threading
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any

from hermetic.errors import HermeticError
from hermetic.fsutil import (
    copy_entry,
    copy_tree,
    find_links,
    hash_tree,
    read_small_file,
    remove_tree,
    sha256_file,
)
from hermetic.manifest import Input, Manifest, Output, load_manifest
from hermetic.meta import (
    ACCEPTED,
    READY,
    WORKING,
    Meta,
    check_transition,
    now_utc,
    read_meta,
    write_meta,
)
from hermetic.project import ENV_DB, ENV_TASK, Project

REQUIRED_FILES = ("main.py", "manifest.yml", "pyproject.toml", "uv.lock", ".python-version")
# Excluded from the snapshot at the top level of the workspace (FR-RUN-4).
TOP_EXCLUDES = frozenset({".git", ".venv", "out", ".tasks", ".docs", ".claude", "CLAUDE.md"})
# Excluded at any depth.
ANY_EXCLUDES = frozenset({"__pycache__"})

Echo = Callable[[str], None]


@dataclass(frozen=True)
class ResolvedInput:
    declared: Input
    source: Path  # real path of the source under `.hermetic/`


@dataclass
class RunOutcome:
    task: str
    success: bool
    failure: str | None
    artifacts: list[str] = field(default_factory=list)
    log_path: Path | None = None


def snapshot_exclude(rel: str) -> bool:
    parts = rel.split("/")
    return (len(parts) == 1 and parts[0] in TOP_EXCLUDES) or parts[-1] in ANY_EXCLUDES


def check_workspace(workspace: Path) -> Manifest:
    """FR-RUN-2: required files exist and the manifest is valid."""
    missing = [f for f in REQUIRED_FILES if not (workspace / f).is_file()]
    if missing:
        raise HermeticError(
            f"workspace is missing {', '.join(missing)}",
            hint="keep main.py, manifest.yml, pyproject.toml, uv.lock and .python-version "
            "at the workspace root ('uv lock' creates uv.lock)",
        )
    return load_manifest(workspace / "manifest.yml")


def _inside(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip("/") + "/")


def resolve_inputs(project: Project, task: str, manifest: Manifest) -> list[ResolvedInput]:
    """FR-RUN-3: resolve every input from `.hermetic/`, never from the workspace."""
    resolved = []
    for item in manifest.inputs:
        if item.kind == "docs":
            base = project.docs_dir
        else:
            other = item.task or ""
            if other == task:
                raise HermeticError(
                    f"input {item.path!r} names the task itself",
                    hint="inputs come from .docs/ or other accepted, shared tasks",
                )
            if not project.task_exists(other):
                raise HermeticError(
                    f"input {item.path!r}: no task named {other!r}",
                    hint="run 'hermetic status' to list tasks",
                )
            meta = read_meta(project.meta_file(other))
            if meta.status != ACCEPTED or not meta.shared:
                raise HermeticError(
                    f"input {item.path!r}: task {other!r} is not accepted and shared",
                    hint="only accepted, shared tasks (those under .tasks/) can be inputs",
                )
            base = project.task_dir(other)
        source = base / item.rest
        real_base = os.path.realpath(base)
        real = os.path.realpath(source)
        if not os.path.exists(real):
            raise HermeticError(
                f"input {item.path!r} does not exist",
                hint="declare only paths that exist under .tasks/ or .docs/",
            )
        if not _inside(real, real_base):
            raise HermeticError(
                f"input {item.path!r} leads outside {item.path.split('/')[0]}",
                hint="declare the file it points to directly",
            )
        resolved.append(ResolvedInput(item, Path(real)))
    return resolved


GIT_FILE_LIMIT = 4096
PACKED_REFS_LIMIT = 1 << 20
REF_RE = re.compile(r"refs/[A-Za-z0-9._/-]+")
COMMIT_RE = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


def _git_text(path: Path, limit: int) -> str | None:
    data = read_small_file(path, limit)
    return None if data is None else data.decode("ascii", errors="replace")


def _commit(value: str | None) -> str | None:
    value = (value or "").strip()
    return value if COMMIT_RE.fullmatch(value) else None


def read_git_commit(workspace: Path) -> str | None:
    """SR-3: read HEAD's commit from `.git` files without running git.

    Only small regular files are read (no links, FIFOs or devices); the ref named by HEAD
    must look like `refs/...` without '..'; the result must be a 40 or 64 digit hex hash.
    """
    git = workspace / ".git"
    try:
        if not stat.S_ISDIR(os.lstat(git).st_mode):
            return None
    except OSError:
        return None
    head = _git_text(git / "HEAD", GIT_FILE_LIMIT)
    if head is None:
        return None
    head = head.strip()
    if not head.startswith("ref:"):
        return _commit(head)
    ref = head[4:].strip()
    if not REF_RE.fullmatch(ref) or ".." in ref:
        return None
    loose = _commit(_git_text(git / ref, GIT_FILE_LIMIT))
    if loose:
        return loose
    packed = _git_text(git / "packed-refs", PACKED_REFS_LIMIT) or ""
    for line in packed.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1] == ref:
            return _commit(parts[0])
    return None


def check_workspace_links(workspace: Path) -> dict[str, str]:
    """Refuse links that are absolute or lead outside the workspace; return the others."""
    real_ws = os.path.realpath(workspace)
    links = find_links(workspace, snapshot_exclude)
    hint = (
        "copy the file into the workspace, or declare data under .tasks/ or .docs/ as an "
        "input in manifest.yml and read it at that path"
    )
    for rel, target in links.items():
        if os.path.isabs(target):
            raise HermeticError(f"workspace link {rel!r} -> {target!r} is absolute", hint=hint)
        if not _inside(os.path.realpath(workspace / rel), real_ws):
            raise HermeticError(
                f"workspace link {rel!r} -> {target!r} leads outside the workspace", hint=hint
            )
    return links


def code_record(code: Path) -> dict[str, str]:
    """Hash of every regular file of the snapshot, and 'link -> target' for every link."""
    record = dict(hash_tree(code))
    record.update({rel: f"link -> {target}" for rel, target in find_links(code).items()})
    return dict(sorted(record.items()))


def check_outputs(out_dir: Path, outputs: list[Output]) -> str | None:
    """FR-RUN-7: return the reason the outputs are unacceptable, or None."""
    for output in outputs:
        path = out_dir / output.path
        if not os.path.lexists(path):
            return f"declared output {output.path!r} is missing"
        mode = os.lstat(path).st_mode
        if output.is_dir:
            if not stat.S_ISDIR(mode):
                return f"declared output {output.path}/ is not a directory"
            for dirpath, dirnames, filenames in os.walk(path, followlinks=False):
                for name in dirnames + filenames:
                    entry_mode = os.lstat(os.path.join(dirpath, name)).st_mode
                    if not (stat.S_ISDIR(entry_mode) or stat.S_ISREG(entry_mode)):
                        rel = os.path.relpath(os.path.join(dirpath, name), out_dir)
                        return f"output {rel!r} is not a regular file or directory"
        elif not stat.S_ISREG(mode):
            return f"declared output {output.path!r} is not a regular file"
    return None


def collect_artifacts(out_dir: Path, artifacts: Path, outputs: list[Output]) -> list[dict]:
    """FR-RUN-8: copy outputs without following links into `artifacts/`; describe each file."""
    for output in outputs:
        source = out_dir / output.path
        target = artifacts / output.path
        target.parent.mkdir(parents=True, exist_ok=True)
        if output.is_dir:
            copy_tree(source, target)
        else:
            copy_entry(source, target)
    return [
        {"path": rel, "size": (artifacts / rel).stat().st_size, "sha256": digest}
        for rel, digest in hash_tree(artifacts).items()
    ]


def input_hashes(item: ResolvedInput) -> list[dict[str, str]]:
    if item.source.is_dir():
        return [
            {"path": f"{item.declared.path}/{rel}", "sha256": digest}
            for rel, digest in hash_tree(item.source).items()
        ]
    return [{"path": item.declared.path, "sha256": sha256_file(item.source)}]


def link_inputs(work: Path, inputs: list[ResolvedInput]) -> None:
    """FR-RUN-5: link each declared input at its declared path, and nothing else."""
    for item in inputs:
        link = work / item.declared.path
        parent = link.parent
        node = work
        for part in parent.relative_to(work).parts:
            node = node / part
            if node.is_symlink():
                raise HermeticError(f"cannot link input {item.declared.path!r}: {node} is a link")
        parent.mkdir(parents=True, exist_ok=True)
        os.symlink(item.source, link)


def _tool_output(argv: list[str]) -> str | None:
    try:
        done = subprocess.run(argv, capture_output=True, text=True, check=False)
    except OSError:
        return None
    text = (done.stdout or done.stderr).strip()
    return text or None


def environment_versions(python: Path) -> dict[str, Any]:
    mac = platform.mac_ver()[0]
    return {
        "python": _tool_output([str(python), "--version"]) if python.exists() else None,
        "uv": _tool_output(["uv", "--version"]),
        "macos": mac or None,
        "platform": platform.platform(),
    }


class RunInterrupted(BaseException):
    """Raised in the main thread when SIGTERM, SIGHUP or SIGINT arrives during a run."""

    def __init__(self, signum: int) -> None:
        super().__init__(signum)
        self.name = signal.Signals(signum).name


INTERRUPT_SIGNALS = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)


@contextmanager
def signals_to_exception() -> Iterator[None]:
    """Turn the first interrupting signal into RunInterrupted; ignore repeats during cleanup."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    fired: list[int] = []

    def handler(signum: int, _frame: object) -> None:
        if not fired:
            fired.append(signum)
            raise RunInterrupted(signum)

    previous = {s: signal.signal(s, handler) for s in INTERRUPT_SIGNALS}
    try:
        yield
    finally:
        for s, h in previous.items():
            signal.signal(s, h)


@dataclass
class Children:
    """The child process of the current step; it runs in its own process group."""

    proc: subprocess.Popen | None = None

    def kill(self) -> None:
        if self.proc is None:
            return
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(self.proc.pid, signal.SIGKILL)
        self.proc.wait()
        self.proc = None


def _stream(
    argv: list[str],
    cwd: Path,
    env: Mapping[str, str],
    log: IO[str],
    echo: Echo,
    children: Children,
) -> int:
    """Run a command in its own process group, sending merged output to terminal and log."""
    try:
        proc = subprocess.Popen(
            argv,
            cwd=cwd,
            env=dict(env),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            text=True,
            errors="replace",
            bufsize=1,
            start_new_session=True,
        )
    except OSError as exc:
        message = f"cannot start {argv[0]}: {exc}\n"
        log.write(message)
        echo(message)
        return 127
    children.proc = proc
    assert proc.stdout is not None
    for line in proc.stdout:
        log.write(line)
        log.flush()
        echo(line)
    code = proc.wait()
    children.kill()  # leftovers of the step's process group
    return code


def _base_env(environ: Mapping[str, str]) -> dict[str, str]:
    drop = (ENV_TASK, ENV_DB, "VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT")
    return {k: v for k, v in environ.items() if k not in drop}


@dataclass
class RunContext:
    project: Project
    task: str
    manifest: Manifest
    inputs: list[ResolvedInput]
    environ: Mapping[str, str]
    echo: Echo
    record: dict[str, Any]
    children: Children = field(default_factory=Children)
    tmp: Path | None = None


def _perform(rc: RunContext) -> str | None:
    """Snapshot, build the run directory, sync, run main.py, collect artifacts.

    Fills `rc.record` as it goes and returns the failure, or None on success.
    """
    project, task, record = rc.project, rc.task, rc.record
    workspace = project.workspace(task)
    code = project.code_dir(task)
    remove_tree(code)
    copy_tree(workspace, code, exclude=snapshot_exclude)
    record["code"] = code_record(code)
    record["git_commit"] = read_git_commit(workspace)

    rc.tmp = Path(tempfile.mkdtemp(prefix="hermetic-run-"))
    work, out, venv = rc.tmp / "work", rc.tmp / "out", rc.tmp / "venv"
    python = venv / "bin" / "python"
    copy_tree(code, work)
    link_inputs(work, rc.inputs)
    out.mkdir()
    env = _base_env(rc.environ)
    with open(project.run_log(task), "a", encoding="utf-8") as log:
        sync = ["uv", "sync", "--locked", "--no-install-project"]
        sync_env = {**env, "UV_PROJECT_ENVIRONMENT": str(venv)}
        sync_code = _stream(sync, work, sync_env, log, rc.echo, rc.children)
        if sync_code != 0:
            failure = f"'uv sync --locked' failed with exit code {sync_code}"
        else:
            run_env = {**env, "HERMETIC_OUT_DIR": str(out), ENV_DB: f"submission__{task}"}
            exit_code = _stream([str(python), "main.py"], work, run_env, log, rc.echo, rc.children)
            record["exit_code"] = exit_code
            if exit_code != 0:
                failure = f"main.py exited with code {exit_code}"
            else:
                failure = check_outputs(out, rc.manifest.outputs)
    if failure is None:
        artifacts = project.artifacts_dir(task)
        record["outputs"] = collect_artifacts(out, artifacts, rc.manifest.outputs)
    record["environment"] = environment_versions(python)
    return failure


def _finish(rc: RunContext, meta: Meta, failure: str | None) -> None:
    """Record the result: status, provenance and the last line of `run.log`."""
    project, task = rc.project, rc.task
    if failure is not None:
        artifacts = project.artifacts_dir(task)
        remove_tree(artifacts)
        artifacts.mkdir()
        rc.record["outputs"] = []
    count = len(rc.record["outputs"])
    footer = (
        f"hermetic: run succeeded; {count} artifact file(s)\n"
        if failure is None
        else f"hermetic: run failed: {failure}\n"
    )
    with open(project.run_log(task), "a", encoding="utf-8") as log:
        log.write(footer)
    rc.echo(footer)
    rc.record.update(finished=now_utc(), success=failure is None, failure=failure)
    meta.status = READY if failure is None else WORKING
    meta.description = rc.manifest.description
    meta.methodology = rc.manifest.methodology
    meta.run = rc.record
    write_meta(project.meta_file(task), meta)


def execute(
    project: Project,
    task: str,
    environ: Mapping[str, str],
    echo: Echo,
) -> RunOutcome:
    """Run the task. The caller holds the project lock."""
    meta = read_meta(project.meta_file(task))
    check_transition(meta, "run")
    workspace = project.workspace(task)
    manifest = check_workspace(workspace)
    inputs = resolve_inputs(project, task, manifest)
    check_workspace_links(workspace)
    input_record = {i.declared.path: input_hashes(i) for i in inputs}

    started_by = "agent" if environ.get(ENV_TASK) else "coordinator"
    started = now_utc()
    record: dict[str, Any] = {
        "started": started,
        "finished": None,
        "exit_code": None,
        "success": False,
        "failure": None,
        "started_by": started_by,
        "git_commit": None,
        "code": {},
        "inputs": input_record,
        "outputs": [],
        "environment": {},
    }
    rc = RunContext(project, task, manifest, inputs, environ, echo, record)

    # Mark the run as in progress before touching any record, so an interrupted run is
    # never mistaken for the previous result.
    meta.status = WORKING
    meta.run = {"in_progress": True, "started": started, "started_by": started_by}
    write_meta(project.meta_file(task), meta)
    artifacts = project.artifacts_dir(task)
    remove_tree(artifacts)
    artifacts.mkdir()
    header = f"hermetic run {task} started {started} by {started_by}\n"
    project.run_log(task).write_text(header, encoding="utf-8")
    echo(header)

    try:
        with signals_to_exception():
            try:
                failure = _perform(rc)
            finally:
                rc.children.kill()
                if rc.tmp is not None:
                    remove_tree(rc.tmp)
    except RunInterrupted as exc:
        _finish(rc, meta, f"interrupted by {exc.name}")
        raise HermeticError(
            f"the run of {task!r} was interrupted by {exc.name} and recorded as failed",
            hint="run 'hermetic run' as a standalone command with the longest Bash timeout, "
            "or in the background, and check 'hermetic status'",
        ) from None
    except BaseException as exc:
        _finish(rc, meta, f"run aborted by an error: {exc}")
        raise
    _finish(rc, meta, failure)
    return RunOutcome(
        task,
        failure is None,
        failure,
        [p["path"] for p in record["outputs"]],
        project.run_log(task),
    )

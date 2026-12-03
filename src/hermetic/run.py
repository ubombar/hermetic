"""The run (README 4.6, DESIGN 4, FR-RUN-1 to FR-RUN-10)."""

import os
import platform
import stat
import subprocess
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any

from hermetic.errors import HermeticError
from hermetic.fsutil import copy_entry, copy_tree, hash_tree, remove_tree, sha256_file
from hermetic.manifest import Input, Manifest, Output, load_manifest
from hermetic.meta import (
    ACCEPTED,
    READY,
    WORKING,
    check_transition,
    now_utc,
    read_meta,
    write_meta,
)
from hermetic.project import ENV_TASK, Project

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


def read_git_commit(workspace: Path) -> str | None:
    """SR-3: read HEAD's commit from `.git` files without running git."""
    git = workspace / ".git"
    try:
        head = (git / "HEAD").read_text().strip()
    except OSError:
        return None
    if not head.startswith("ref:"):
        return head or None
    ref = head[4:].strip()
    try:
        return (git / ref).read_text().strip() or None
    except OSError:
        pass
    try:
        for line in (git / "packed-refs").read_text().splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[1] == ref:
                return parts[0]
    except OSError:
        pass
    return None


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


def _stream(argv: list[str], cwd: Path, env: Mapping[str, str], log: IO[str], echo: Echo) -> int:
    """Run a command, sending merged stdout and stderr to the terminal and the log."""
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
        )
    except OSError as exc:
        message = f"cannot start {argv[0]}: {exc}\n"
        log.write(message)
        echo(message)
        return 127
    assert proc.stdout is not None
    for line in proc.stdout:
        log.write(line)
        echo(line)
    return proc.wait()


def _base_env(environ: Mapping[str, str]) -> dict[str, str]:
    env = {k: v for k, v in environ.items() if k not in (ENV_TASK, "VIRTUAL_ENV")}
    env.pop("UV_PROJECT_ENVIRONMENT", None)
    return env


def execute(
    project: Project,
    task: str,
    environ: Mapping[str, str],
    echo: Echo,
) -> RunOutcome:
    """Run the task. The caller holds the project lock."""
    meta_path = project.meta_file(task)
    meta = read_meta(meta_path)
    check_transition(meta, "run")
    workspace = project.workspace(task)
    manifest = check_workspace(workspace)
    inputs = resolve_inputs(project, task, manifest)

    started_by = "agent" if environ.get(ENV_TASK) else "coordinator"
    started = now_utc()

    code = project.code_dir(task)
    remove_tree(code)
    copy_tree(workspace, code, exclude=snapshot_exclude)
    code_hashes = hash_tree(code)
    git_commit = read_git_commit(workspace)

    artifacts = project.artifacts_dir(task)
    log_path = project.run_log(task)
    tmp = Path(tempfile.mkdtemp(prefix="hermetic-run-"))
    exit_code: int | None = None
    failure: str | None = None
    produced: list[dict] = []
    python = tmp / "venv" / "bin" / "python"
    try:
        work, out = tmp / "work", tmp / "out"
        copy_tree(code, work)
        link_inputs(work, inputs)
        out.mkdir()
        env = _base_env(environ)
        with open(log_path, "w", encoding="utf-8") as log:
            header = f"hermetic run {task} started {started} by {started_by}\n"
            log.write(header)
            echo(header)
            sync_env = {**env, "UV_PROJECT_ENVIRONMENT": str(tmp / "venv")}
            sync_code = _stream(
                ["uv", "sync", "--locked", "--no-install-project"], work, sync_env, log, echo
            )
            if sync_code != 0:
                failure = f"'uv sync --locked' failed with exit code {sync_code}"
            else:
                run_env = {**env, "HERMETIC_OUT_DIR": str(out)}
                exit_code = _stream([str(python), "main.py"], work, run_env, log, echo)
                if exit_code != 0:
                    failure = f"main.py exited with code {exit_code}"
                else:
                    failure = check_outputs(out, manifest.outputs)
            remove_tree(artifacts)
            artifacts.mkdir()
            if failure is None:
                produced = collect_artifacts(out, artifacts, manifest.outputs)
                footer = f"hermetic: run succeeded; {len(produced)} artifact file(s)\n"
            else:
                footer = f"hermetic: run failed: {failure}\n"
            log.write(footer)
            echo(footer)
        finished = now_utc()
        versions = environment_versions(python)
    finally:
        remove_tree(tmp)

    meta.status = READY if failure is None else WORKING
    meta.description = manifest.description
    meta.methodology = manifest.methodology
    meta.run = {
        "started": started,
        "finished": finished,
        "exit_code": exit_code,
        "success": failure is None,
        "failure": failure,
        "started_by": started_by,
        "git_commit": git_commit,
        "code": code_hashes,
        "inputs": {i.declared.path: input_hashes(i) for i in inputs},
        "outputs": produced,
        "environment": versions,
    }
    write_meta(meta_path, meta)
    return RunOutcome(task, failure is None, failure, [p["path"] for p in produced], log_path)

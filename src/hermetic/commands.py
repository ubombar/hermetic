"""One function per command; agent restrictions (FR-AG-1, FR-AG-2)."""

import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path

from hermetic import links, run
from hermetic.config import Config, load_config
from hermetic.errors import HermeticError
from hermetic.fsutil import atomic_write_text, make_read_only, make_writable, remove_tree
from hermetic.meta import (
    ACCEPTED,
    FAILED,
    REJECTED,
    WORKING,
    Meta,
    check_transition,
    now_utc,
    read_meta,
    write_meta,
)
from hermetic.names import validate_task_name
from hermetic.project import ENV_DB, ENV_ROOT, ENV_TASK, Project, find_project

COORDINATOR_IMPORT = "@.hermetic/COORDINATOR.md"
BRIEF_PLACEHOLDER = "TODO: the coordinator writes the research brief here, with the researcher."
# Template file name -> workspace file name (dotfiles are stored without the dot).
WORKSPACE_FILES = {
    "main.py": "main.py",
    "manifest.yml": "manifest.yml",
    "pyproject.toml": "pyproject.toml",
    "python-version": ".python-version",
    "gitignore": ".gitignore",
}


@dataclass(frozen=True)
class Context:
    """Where and how a command is invoked."""

    cwd: Path
    env: Mapping[str, str]
    notify: Callable[[str], None] = field(default=lambda message: None)

    @property
    def agent_task(self) -> str | None:
        return self.env.get(ENV_TASK) or None


@dataclass(frozen=True)
class StartPlan:
    task: str
    argv: list[str]
    env: dict[str, str]
    cwd: Path


@dataclass
class InitResult:
    root: Path
    created: list[str] = field(default_factory=list)


ExecFn = Callable[[StartPlan], None]
Runner = Callable[..., subprocess.CompletedProcess]


def templates() -> Traversable:
    return resources.files("hermetic") / "templates"


def render(name: str, task: str = "") -> str:
    node = templates()
    for part in name.split("/"):
        node = node / part
    return node.read_text(encoding="utf-8").replace("{{task}}", task)


# Agent restrictions -------------------------------------------------------------------


def refuse_agent(ctx: Context, command: str) -> None:
    """FR-AG-2: commands that task sessions may not run."""
    if ctx.agent_task:
        raise HermeticError(
            f"'hermetic {command}' cannot be run from a task session ({ENV_TASK}={ctx.agent_task})",
            hint="ask the researcher or the coordinator session 'hermetic' to do it",
        )


def resolve_task(ctx: Context, project: Project, given: str | None) -> str:
    """FR-AG-1: the task is HERMETIC_TASK in a task session, else the required argument."""
    agent = ctx.agent_task
    if agent:
        validate_task_name(agent)
        if given is not None and given != agent:
            raise HermeticError(
                f"this task session belongs to task {agent!r} and may not act on {given!r}",
                hint=f"omit the task name or use {agent!r}",
            )
        return project.require_task(agent)
    if not given:
        raise HermeticError(
            "a task name is required", hint="name the task, e.g. 'hermetic run demo'"
        )
    return project.require_task(given)


def locked(ctx: Context, project: Project, command: str, task: str = ""):
    """The project lock, announcing through `ctx.notify` when another command holds it."""
    holder = " ".join(p for p in ("hermetic", command, task) if p)
    return project.lock(
        holder=holder,
        on_wait=lambda other: ctx.notify(f"waiting for another hermetic command ({other})"),
    )


def open_project(ctx: Context) -> tuple[Project, Config]:
    project = find_project(ctx.cwd, ctx.env)
    return project, load_config(project.config_file)


def _freeze(project: Project, task: str) -> None:
    make_read_only(project.task_dir(task))


def _update_frozen_meta(project: Project, task: str, meta: Meta) -> None:
    """FR-FREEZE-1: lift the freeze only to update `meta.yml`, then restore it."""
    task_dir, meta_file = project.task_dir(task), project.meta_file(task)
    make_writable(task_dir, recursive=False)
    make_writable(meta_file, recursive=False)
    try:
        write_meta(meta_file, meta)
    finally:
        make_read_only(meta_file)
        make_read_only(task_dir, recursive=False)


# Commands -----------------------------------------------------------------------------


def init(ctx: Context) -> InitResult:
    """FR-INIT-1, FR-INIT-2."""
    refuse_agent(ctx, "init")
    project = Project(ctx.cwd.resolve())
    result = InitResult(project.root)

    def create_file(path: Path, text: str) -> None:
        if not os.path.lexists(path):
            atomic_write_text(path, text)
            result.created.append(str(path.relative_to(project.root)))

    for folder in (project.state_dir, project.docs_dir, project.tasks_dir):
        if not folder.exists():
            folder.mkdir(parents=True)
            result.created.append(str(folder.relative_to(project.root)) + "/")
    create_file(project.config_file, render("hermetic.yml"))
    create_file(project.coordinator_file, render("COORDINATOR.md"))

    claude_md = project.root_claude_md
    if claude_md.exists():
        text = claude_md.read_text(encoding="utf-8")
        if COORDINATOR_IMPORT not in (line.strip() for line in text.splitlines()):
            sep = "" if not text or text.endswith("\n") else "\n"
            atomic_write_text(claude_md, f"{text}{sep}{COORDINATOR_IMPORT}\n")
            result.created.append("CLAUDE.md (import line added)")
    else:
        create_file(claude_md, f"{COORDINATOR_IMPORT}\n")
    return result


def _check(runner: Runner, argv: list[str], cwd: Path, what: str) -> None:
    env = {k: v for k, v in os.environ.items() if k not in ("VIRTUAL_ENV", ENV_TASK)}
    try:
        done = runner(argv, cwd=cwd, env=env, capture_output=True, text=True, check=False)
    except OSError as exc:
        raise HermeticError(f"cannot run {argv[0]}: {exc}", hint=f"install {argv[0]}") from exc
    if done.returncode != 0:
        detail = (done.stderr or done.stdout or "").strip()
        raise HermeticError(f"{what} failed: {detail}", hint=f"check that {argv[0]} works")


def new(ctx: Context, task: str, brief: str | None = None, runner: Runner = subprocess.run) -> Path:
    """FR-NEW-1 to FR-NEW-5."""
    refuse_agent(ctx, "new")
    validate_task_name(task)
    project, config = open_project(ctx)
    with locked(ctx, project, "new", task):
        if os.path.lexists(project.task_dir(task)):
            raise HermeticError(f"task {task!r} already exists", hint="choose another name")
        project.tasks_dir.mkdir(parents=True, exist_ok=True)
        try:
            _create_workspace(project, task, brief, runner)
            write_meta(project.meta_file(task), Meta(task=task, created=now_utc(), status=WORKING))
        except BaseException:
            remove_tree(project.task_dir(task))
            raise
        links.refresh(project, config)
    return project.workspace(task)


def _create_workspace(project: Project, task: str, brief: str | None, runner: Runner) -> None:
    workspace = project.workspace(task)
    workspace.mkdir(parents=True)
    for source, target in WORKSPACE_FILES.items():
        (workspace / target).write_text(render(f"workspace/{source}", task), encoding="utf-8")
    text = (brief or "").strip() or BRIEF_PLACEHOLDER
    claude_md = f"# Task `{task}`\n\n## Brief\n\n{text}\n\n{render('claude_rules.md', task)}"
    (workspace / "CLAUDE.md").write_text(claude_md, encoding="utf-8")
    _check(runner, ["uv", "lock", "--quiet"], workspace, "'uv lock'")
    _check(runner, ["git", "init", "--quiet"], workspace, "'git init'")
    _check(
        runner,
        ["git", "config", "user.name", f"hermetic agent ({task})"],
        workspace,
        "'git config'",
    )
    _check(
        runner, ["git", "config", "user.email", f"{task}@hermetic.local"], workspace, "'git config'"
    )
    _check(runner, ["git", "config", "commit.gpgsign", "false"], workspace, "'git config'")
    _check(runner, ["git", "add", "-A"], workspace, "'git add'")
    _check(
        runner,
        ["git", "commit", "--quiet", "--no-verify", "-m", "Initial workspace"],
        workspace,
        "'git commit'",
    )


def default_exec(plan: StartPlan) -> None:
    """Replace the current process with Claude Code."""
    if shutil.which(plan.argv[0], path=plan.env.get("PATH")) is None:
        raise HermeticError(f"{plan.argv[0]!r} is not on PATH", hint="install Claude Code")
    os.chdir(plan.cwd)
    os.execvpe(plan.argv[0], plan.argv, plan.env)


def plan_start(ctx: Context, task: str | None) -> StartPlan:
    """FR-START-1: refuse final tasks, refresh links and settings, build the command."""
    project, config = open_project(ctx)
    name = resolve_task(ctx, project, task)
    with locked(ctx, project, "start", name):
        check_transition(read_meta(project.meta_file(name)), "start")
        links.refresh(project, config)
    argv = [
        "claude",
        "--settings",
        str(project.settings_file(name)),
        "--remote-control",
        name,
        "--model",
        config.model,
    ]
    env = {
        **ctx.env,
        ENV_TASK: name,
        ENV_ROOT: str(project.root),
        ENV_DB: f"test__{name}",
    }
    return StartPlan(name, argv, env, project.workspace(name))


def start(
    ctx: Context,
    task: str | None,
    exec_fn: ExecFn = default_exec,
    isatty: Callable[[], bool] = lambda: sys.stdin.isatty(),
) -> StartPlan:
    plan = plan_start(ctx, task)
    if not isatty():
        raise HermeticError(
            "'hermetic start' needs an interactive terminal (stdin is not a TTY)",
            hint=f"the researcher runs 'hermetic start {plan.task}' in a terminal; "
            "sessions must not run it",
        )
    exec_fn(plan)
    return plan


def run_task(ctx: Context, task: str | None, echo: run.Echo) -> run.RunOutcome:
    project, _config = open_project(ctx)
    name = resolve_task(ctx, project, task)
    with locked(ctx, project, "run", name):
        return run.execute(project, name, ctx.env, echo)


def _decide(ctx: Context, task: str | None, command: str, status: str, reason: str | None) -> Meta:
    project, config = open_project(ctx)
    name = resolve_task(ctx, project, task)
    if reason is not None and not reason.strip():
        raise HermeticError("the reason must not be empty", hint='pass --reason "<why>"')
    with locked(ctx, project, command, name):
        meta = read_meta(project.meta_file(name))
        check_transition(meta, command)
        meta.status = status
        meta.decided = now_utc()
        if reason is not None:
            meta.reason = reason.strip()
        if status == ACCEPTED:
            meta.shared = True
        write_meta(project.meta_file(name), meta)
        _freeze(project, name)
        if status == ACCEPTED:
            links.refresh(project, config)
    return meta


def fail(ctx: Context, task: str | None, reason: str) -> Meta:
    """FR-FAIL-1."""
    return _decide(ctx, task, "fail", FAILED, reason)


def accept(ctx: Context, task: str) -> Meta:
    """FR-ACC-1."""
    refuse_agent(ctx, "accept")
    return _decide(ctx, task, "accept", ACCEPTED, None)


def reject(ctx: Context, task: str, reason: str) -> Meta:
    """FR-REJ-1."""
    refuse_agent(ctx, "reject")
    return _decide(ctx, task, "reject", REJECTED, reason)


def set_shared(ctx: Context, task: str, shared: bool) -> Meta:
    """FR-SHARE-1."""
    refuse_agent(ctx, "share" if shared else "unshare")
    project, config = open_project(ctx)
    name = resolve_task(ctx, project, task)
    with locked(ctx, project, "share" if shared else "unshare", name):
        meta = read_meta(project.meta_file(name))
        check_transition(meta, "share" if shared else "unshare")
        meta.shared = shared
        _update_frozen_meta(project, name, meta)
        links.refresh(project, config)
    return meta


INTERRUPTED = "interrupted: the run ended without recording a result"


def mark_stale_runs(project: Project, metas: list[Meta]) -> list[Meta]:
    """Show an in-progress run as interrupted when no hermetic command holds the lock.

    Only the returned copies change; `meta.yml` is fixed by the next run of the task.
    """
    if not any(m.run and m.run.get("in_progress") for m in metas) or project.lock_is_held():
        return metas
    for m in metas:
        if m.run and m.run.get("in_progress"):
            m.run = {**m.run, "in_progress": False, "success": False, "failure": INTERRUPTED}
    return metas


def status(ctx: Context, task: str | None) -> tuple[Project, list[Meta]]:
    """FR-STATUS-1: every task, or one task (always the own task in a task session)."""
    project = find_project(ctx.cwd, ctx.env)
    if task is None and not ctx.agent_task:
        names = project.task_names()
    else:
        names = [resolve_task(ctx, project, task)]
    return project, mark_stale_runs(project, [read_meta(project.meta_file(t)) for t in names])

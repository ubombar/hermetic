"""The `hermetic` host command-line interface (README 6.1)."""

import argparse
import sys
from collections.abc import Callable
from pathlib import Path

from hermetic import __version__, config, gitops, ingest, names, state, tasks
from hermetic.display import safe
from hermetic.errors import HermeticError
from hermetic.lock import project_lock
from hermetic.manifest import parse_text
from hermetic.paths import Project

DESCRIPTION_WIDTH = 60


def _err(message: str) -> None:
    """Print to stderr; messages can contain agent-derived text, so they are sanitised."""
    print(safe(message, multiline=True), file=sys.stderr)


def cmd_init(args: argparse.Namespace) -> int:
    """`hermetic init` (FR-INIT-1 to FR-INIT-3)."""
    result = tasks.init_project(Path.cwd())
    for item in result.created:
        print(f"created {item}")
    for entry in result.gitignore_added:
        print(f"added {entry} to .gitignore")
    if not result.created and not result.gitignore_added:
        print("already initialised; nothing changed")
    else:
        print("next: set 'image' in .hermetic.yml and the token in .hermetic.secrets.env")
    return 0


def _validate_args(args: argparse.Namespace) -> None:
    if getattr(args, "task", None) is not None:
        names.validate_task(args.task)
    if getattr(args, "version", None) is not None:
        names.validate_version(args.version)


def finish_exited_runs(project: Project) -> None:
    """Hook for finishing exited run containers (DESIGN 7.2); implemented in phase 4."""


def preamble(args: argparse.Namespace) -> Project:
    """DESIGN 4.1: locate the project, then recovery, ingest and finishing runs under the lock.

    Commands that change state take the lock again for their own change.
    """
    project = Project.find()
    config.load_config(project.config_file)
    _validate_args(args)
    with project_lock(project):
        for message in ingest.recover(project):
            _err(message if message.startswith("warning:") else f"recovery: {message}")
        report = ingest.run(project)
        finish_exited_runs(project)
    for task, version in report.ingested:
        _err(f"ingested {task} {version}")
    for task, name, reason in report.rejected:
        _err(f"rejected submission file {task}/{name}: {reason}")
    for message in report.errors:
        _err(f"warning: ingest: {message}")
    return project


def _not_implemented(args: argparse.Namespace) -> int:
    """Placeholder for commands of later phases; runs the preamble first (FR-INIT-4, FR-ING-1)."""
    preamble(args)
    raise HermeticError(
        f"'hermetic {args.command_name}' is not implemented yet",
        hint="this version of Hermetic implements 'init' and 'sub ps'",
    )


def _description(project: Project, commit: str) -> str:
    raw = gitops.read_blob(gitops.mirror_args(project.mirror), commit, "manifest.yml", 1 << 20)
    if raw is None:
        return "(no manifest)"
    try:
        manifest, _ = parse_text(raw.decode("utf-8"))
    except UnicodeDecodeError:
        manifest = None
    if manifest is None:
        return "(invalid manifest)"
    line = manifest.description.splitlines()[0]
    return line if len(line) <= DESCRIPTION_WIDTH else line[: DESCRIPTION_WIDTH - 3] + "..."


def _table(rows: list[list[str]]) -> str:
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    return "\n".join(
        "  ".join(cell.ljust(w) for cell, w in zip(row, widths, strict=True)).rstrip()
        for row in rows
    )


def cmd_sub_ps(args: argparse.Namespace) -> int:
    """`hermetic sub ps [-a]` (FR-REV-9)."""
    project = preamble(args)
    states = state.STATES if args.all else ("waiting",)
    rows = [["TASK", "VERSION", "STATE", "RUN STATUS", "SUBMITTED", "DESCRIPTION"]]
    for sub in state.list_all(project, states):
        try:
            status = sub.status()
            run_status, submitted = status.run_status, status.submitted
            description = _description(project, status.commit)
        except HermeticError:
            run_status, submitted, description = "?", "?", "(unreadable status.yml)"
        cells = [sub.task, sub.version, sub.state, run_status, submitted, description]
        rows.append([safe(cell) for cell in cells])
    print(_table(rows))
    return 0


def _sub(
    group: "argparse._SubParsersAction[argparse.ArgumentParser]",
    name: str,
    help_text: str,
    handler: Callable[[argparse.Namespace], int],
    command_name: str,
) -> argparse.ArgumentParser:
    parser = group.add_parser(name, help=help_text, description=help_text)
    parser.set_defaults(handler=handler, command_name=command_name)
    return parser


def _submission_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("task", help="task name, e.g. rtt_study")
    parser.add_argument("version", help="submission version, e.g. v3")


def _quiet(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--quiet", action="store_true", help="do not send the one-line pointer to the agent"
    )


def build_parser() -> argparse.ArgumentParser:
    """The argument parser for every host command of README 6.1."""
    parser = argparse.ArgumentParser(
        prog="hermetic",
        description="Isolated environments for research agents, with controlled publishing.",
    )
    parser.add_argument("--version", action="version", version=f"hermetic {__version__}")
    nouns = parser.add_subparsers(dest="noun", metavar="<command>", required=True)
    ni = _not_implemented

    _sub(nouns, "init", "create the project configuration and layout here", cmd_init, "init")

    task = nouns.add_parser("task", help="manage research tasks", description="Manage tasks.")
    task_verbs = task.add_subparsers(dest="verb", metavar="<verb>", required=True)
    p = _sub(task_verbs, "create", "create a task and its workspace", ni, "task create")
    p.add_argument("task", help="task name (snake_case)")
    p = _sub(task_verbs, "rm", "remove a task (its accepted history stays)", ni, "task rm")
    p.add_argument("task", help="task name")
    p.add_argument("--force", action="store_true", help="stop a run in progress first")
    p = _sub(task_verbs, "ps", "list tasks with a running agent container", ni, "task ps")
    p.add_argument("-a", "--all", action="store_true", help="list all tasks")

    cont = nouns.add_parser(
        "container", help="start or stop agent containers", description="Agent containers."
    )
    cont_verbs = cont.add_subparsers(dest="verb", metavar="<verb>", required=True)
    p = _sub(cont_verbs, "up", "start the task's agent container", ni, "container up")
    p.add_argument("task", help="task name")
    p = _sub(cont_verbs, "down", "stop and remove the agent container", ni, "container down")
    p.add_argument("task", help="task name")

    sub = nouns.add_parser("sub", help="review submissions", description="Submissions.")
    sub_verbs = sub.add_subparsers(dest="verb", metavar="<verb>", required=True)
    p = _sub(sub_verbs, "ps", "list waiting submissions", cmd_sub_ps, "sub ps")
    p.add_argument("-a", "--all", action="store_true", help="include accepted and rejected")
    p = _sub(sub_verbs, "run", "run a waiting submission and wait for it", ni, "sub run")
    _submission_args(p)
    _quiet(p)
    p = _sub(sub_verbs, "logs", "show run logs", ni, "sub logs")
    _submission_args(p)
    p.add_argument("-f", "--follow", action="store_true", help="follow a running submission")
    p = _sub(sub_verbs, "inspect", "show status, manifest, outputs, provenance", ni, "sub inspect")
    _submission_args(p)
    p = _sub(sub_verbs, "accept", "accept a successful run into the history", ni, "sub accept")
    _submission_args(p)
    _quiet(p)
    p = _sub(sub_verbs, "reject", "reject a waiting submission", ni, "sub reject")
    _submission_args(p)
    p.add_argument("--reason", required=True, help="why the submission is rejected")
    _quiet(p)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Entry point of `hermetic`. Returns the exit code."""
    args = build_parser().parse_args(argv)
    try:
        return args.handler(args)
    except HermeticError as e:
        _err(f"error: {e.message}")
        if e.hint:
            _err(f"hint: {e.hint}")
        return 1
    except OSError as e:
        _err(f"error: {e.strerror or e}" + (f": {e.filename}" if e.filename else ""))
        _err("hint: check the file system and permissions of the project, then try again")
        return 1
    except KeyboardInterrupt:
        _err("interrupted")
        return 130

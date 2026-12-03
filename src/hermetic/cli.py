"""The `hermetic` host command-line interface (README 6.1)."""

import argparse
import sys
from collections.abc import Callable
from pathlib import Path

from hermetic import __version__, config, names, tasks
from hermetic.errors import HermeticError
from hermetic.paths import Project


def _err(message: str) -> None:
    print(message, file=sys.stderr)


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


def _not_implemented(args: argparse.Namespace) -> int:
    """Placeholder for commands of later phases. Locates the project first (FR-INIT-4)."""
    project = Project.find()
    config.load_config(project.config_file)
    if getattr(args, "task", None) is not None:
        names.validate_task(args.task)
    if getattr(args, "version", None) is not None:
        names.validate_version(args.version)
    raise HermeticError(
        f"'hermetic {args.command_name}' is not implemented yet",
        hint="this version of Hermetic only implements 'hermetic init'",
    )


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
    p = _sub(sub_verbs, "ps", "list waiting submissions", ni, "sub ps")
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
    except KeyboardInterrupt:
        _err("interrupted")
        return 130

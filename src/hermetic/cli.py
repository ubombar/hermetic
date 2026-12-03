"""Command line: parsing, output formatting, error printing. The only module that prints."""

import argparse
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from hermetic import commands
from hermetic.errors import HermeticError
from hermetic.meta import Meta
from hermetic.project import Project


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hermetic",
        description="Traceable research tasks for sandboxed Claude Code agents.",
    )
    sub = parser.add_subparsers(dest="command", required=True, metavar="<command>")

    sub.add_parser("init", help="create .hermetic.yml and .hermetic/ in the current directory")

    p = sub.add_parser("new", help="create a task")
    p.add_argument("task")
    p.add_argument("--brief", help="the research brief written into the task's CLAUDE.md")

    p = sub.add_parser("start", help="start Claude Code for a task in this terminal")
    p.add_argument("task", nargs="?")

    p = sub.add_parser("run", help="run a task's main.py from a snapshot")
    p.add_argument("task", nargs="?")

    p = sub.add_parser("fail", help="mark a task failed and freeze it")
    p.add_argument("task", nargs="?")
    p.add_argument("--reason", required=True)

    p = sub.add_parser("accept", help="accept a ready task, freeze and share it")
    p.add_argument("task")

    p = sub.add_parser("reject", help="reject a ready task and freeze it")
    p.add_argument("task")
    p.add_argument("--reason", required=True)

    p = sub.add_parser("share", help="link an accepted task into every workspace again")
    p.add_argument("task")

    p = sub.add_parser("unshare", help="remove an accepted task's links from every workspace")
    p.add_argument("task")

    p = sub.add_parser("status", help="list tasks, or show one task")
    p.add_argument("task", nargs="?")
    return parser


def _notify(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


STANDALONE_HINT = (
    "run 'hermetic run' / 'hermetic fail' as a standalone command, not combined with other commands"
)


def _print_os_error(exc: OSError) -> None:
    where = f": {exc.filename}" if exc.filename else ""
    print(f"error: {exc.strerror or exc}{where}", file=sys.stderr)
    if isinstance(exc, PermissionError) and ".hermetic" in str(exc.filename or ""):
        print(f"hint: {STANDALONE_HINT}", file=sys.stderr)


def _echo(text: str) -> None:
    print(text, end="", flush=True)


def _last_run(meta: Meta) -> str:
    if not meta.run:
        return "-"
    if meta.run.get("in_progress"):
        return f"running since {meta.run.get('started', '?')}"
    if not meta.run.get("finished"):
        return f"{meta.run.get('started', '?')} ({meta.run.get('failure') or 'failed'})"
    result = "ok" if meta.run.get("success") else "failed"
    return f"{meta.run.get('finished', '?')} ({result})"


def format_table(metas: list[Meta]) -> str:
    if not metas:
        return "no tasks yet; create one with 'hermetic new <task>'"
    rows = [("TASK", "STATUS", "SHARED", "LAST RUN")]
    for m in metas:
        shared = "-" if m.shared is None else ("yes" if m.shared else "no")
        rows.append((m.task, m.status, shared, _last_run(m)))
    widths = [max(len(r[i]) for r in rows) for i in range(3)]
    return "\n".join(
        "  ".join(cell.ljust(widths[i]) for i, cell in enumerate(r[:3])) + "  " + r[3] for r in rows
    )


def format_details(project: Project, meta: Meta) -> str:
    lines = [
        f"task:        {meta.task}",
        f"status:      {meta.status}",
        f"created:     {meta.created}",
    ]
    if meta.shared is not None:
        lines.append(f"shared:      {'yes' if meta.shared else 'no'}")
    if meta.decided:
        lines.append(f"decided:     {meta.decided}")
    if meta.reason:
        lines.append(f"reason:      {meta.reason}")
    if meta.description:
        lines.append(f"description: {meta.description}")
    if meta.methodology:
        lines.append(f"methodology: {meta.methodology}")
    run = meta.run
    if not run:
        lines.append("last run:    none")
    else:
        lines.append("last run:")
        if run.get("in_progress"):
            result = "in progress (another hermetic command is running it)"
        else:
            result = "success" if run.get("success") else "failure"
        lines.append(f"  result:      {result}")
        if run.get("failure"):
            lines.append(f"  failure:     {run['failure']}")
        lines.append(f"  started:     {run.get('started')} by {run.get('started_by')}")
        lines.append(f"  finished:    {run.get('finished')}")
        lines.append(f"  exit code:   {run.get('exit_code')}")
        lines.append(f"  git commit:  {run.get('git_commit') or '-'}")
        lines.append(f"  code files:  {len(run.get('code') or {})}")
        env = run.get("environment") or {}
        lines.append(f"  environment: {', '.join(f'{k} {v}' for k, v in env.items() if v)}")
        for path, files in (run.get("inputs") or {}).items():
            lines.append(f"  input:       {path} ({len(files)} file(s))")
        for out in run.get("outputs") or []:
            size, digest = out["size"], out["sha256"][:12]
            lines.append(f"  artifact:    {out['path']} ({size} bytes, sha256 {digest}...)")
    lines.append(f"folder:      {project.task_dir(meta.task)}")
    return "\n".join(lines)


def dispatch(args: argparse.Namespace, ctx: commands.Context) -> int:
    match args.command:
        case "init":
            result = commands.init(ctx)
            if result.created:
                print(f"initialised Hermetic in {result.root}")
                for item in result.created:
                    print(f"  created {item}")
            else:
                print(f"Hermetic is already initialised in {result.root}; nothing changed")
            print(
                "next: put material into .hermetic/docs/ and start the coordinator with "
                "'claude --remote-control hermetic'"
            )
        case "new":
            workspace = commands.new(ctx, args.task, args.brief)
            print(f"created task {args.task!r} in {workspace}")
            print(
                f"next: write the brief in {workspace / 'CLAUDE.md'}, then "
                f"'hermetic start {args.task}'"
            )
        case "start":
            commands.start(ctx, args.task)
        case "run":
            outcome = commands.run_task(ctx, args.task, _echo)
            if outcome.success:
                print(f"run of {outcome.task!r} succeeded; status ready")
                for path in outcome.artifacts:
                    print(f"  artifact: {path}")
            else:
                print(
                    f"run of {outcome.task!r} failed: {outcome.failure}; status working",
                    file=sys.stderr,
                )
            print(f"log: {outcome.log_path}")
            return 0 if outcome.success else 1
        case "fail":
            meta = commands.fail(ctx, args.task, args.reason)
            print(f"task {meta.task!r} is now failed and frozen")
        case "accept":
            meta = commands.accept(ctx, args.task)
            print(f"task {meta.task!r} is now accepted, frozen and shared")
        case "reject":
            meta = commands.reject(ctx, args.task, args.reason)
            print(f"task {meta.task!r} is now rejected and frozen")
        case "share" | "unshare":
            meta = commands.set_shared(ctx, args.task, args.command == "share")
            state = "shared with" if meta.shared else "unshared from"
            print(f"task {meta.task!r} is now {state} every workspace")
        case "status":
            project, metas = commands.status(ctx, args.task)
            if args.task is None and not ctx.agent_task:
                print(format_table(metas))
            else:
                print(format_details(project, metas[0]))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    ctx = commands.Context(cwd=Path.cwd(), env=dict(os.environ), notify=_notify)
    try:
        return dispatch(args, ctx)
    except HermeticError as exc:
        print(f"error: {exc.message}", file=sys.stderr)
        if exc.hint:
            print(f"hint: {exc.hint}", file=sys.stderr)
        return 1
    except OSError as exc:
        _print_os_error(exc)
        return 1
    except KeyboardInterrupt:
        print("error: interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())

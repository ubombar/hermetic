"""Command-line interface. The only module that prints."""

import os
import sys
from pathlib import Path

import click

from hermetic import __version__
from hermetic.errors import HermeticError

AGENT_COMMANDS = ("explore", "run", "finish")


class Group(click.Group):
    def invoke(self, ctx: click.Context):
        try:
            return super().invoke(ctx)
        except HermeticError as exc:
            click.echo(f"error: {exc}", err=True)
            sys.exit(1)


def agent_question() -> str | None:
    from hermetic.repo import agent_question as find

    return find(Path.cwd(), os.environ)


def steering(ws: str, what: str) -> HermeticError:
    """The refusal inside an agent's worktree, written for the agent (SPEC 3.9)."""
    return HermeticError(
        f"{what} is not available inside the agent worktree of {ws}. If you are the research "
        "agent: only `hermetic explore`, `hermetic run` and `hermetic finish` work here, for "
        f"{ws} only; work in workspace/ and, when you are done, run `hermetic finish`."
    )


def refuse_in_agent(command: str) -> None:
    ws = agent_question()
    if ws is not None:
        raise steering(ws, f"`hermetic {command}`")


def resolve(command: str, ws: str | None) -> str:
    """The workspace ID for explore, run and finish: inside an agent's worktree, its own."""
    from hermetic.repo import workspace_id

    own = agent_question()
    if own is None:
        if ws is None:
            raise HermeticError(f"give the workspace ID, e.g. hermetic {command} Q0001")
        return workspace_id(ws)
    if ws is not None and workspace_id(ws) != own:
        raise steering(own, f"`hermetic {command} {workspace_id(ws)}`")
    return own


@click.group(cls=Group, context_settings={"help_option_names": ["-h", "--help"]})
@click.version_option(__version__, prog_name="hermetic")
def main() -> None:
    """Research workspaces for Claude Code and traceable marimo runs.

    \b
    How it works:
      hermetic init                       set up .hermetic/ in your repo (once)
      hermetic new "Title" <<'EOF' ...    ask a question: workspace Q0001, committed
      hermetic agent Q0001                start its Claude Code agent in its own worktree
        the agent: hermetic explore → commit → hermetic run → commit → hermetic finish
      review the run, then either
        git merge worktree-q0001          take the work into main, or
        hermetic agent Q0001 --resume     ask the agent for more (it finishes again)

    \b
    Inside an agent's worktree only `explore`, `run` and `finish` work, for its own
    question; the ID can be left out there.

    Run `hermetic help COMMAND` for the details of a command.
    """


@main.command("help")
@click.argument("command", required=False)
@click.pass_context
def help_(ctx: click.Context, command: str | None) -> None:
    """Show this overview, or the details of COMMAND."""
    group = ctx.parent.command if ctx.parent else main
    if command is None:
        click.echo(group.get_help(ctx.parent))
        return
    cmd = main.get_command(ctx, command)
    if cmd is None:
        raise HermeticError(f"no command {command!r}: run `hermetic help` for the list")
    with click.Context(cmd, info_name=command, parent=ctx.parent) as sub:
        click.echo(cmd.get_help(sub))


@main.command()
def init() -> None:
    """Set up hermetic in this repository (runs git init if needed).

    Runs `git init` first when the folder is not in a git repository.

    Creates .hermetic/ (the CLAUDE.md template, workspaces/, runs/) and adds
    .claude/worktrees/ and __marimo__/ to .gitignore. Never commits.
    """
    refuse_in_agent("init")
    from hermetic.init import init as do_init

    click.echo(do_init(Path.cwd()))


@main.command()
def doctor() -> None:
    """Check that agents can work here: git, uv, marimo, claude, ClickHouse.

    Checks the repository is initialised; uv, marimo and claude are available; and the
    ClickHouse user can connect, run SYSTEM FLUSH LOGS, read system.query_log, and
    create, write and read a table (in the database hermetic_doctor). Reports every
    problem at once; exits non-zero if any check fails.
    """
    refuse_in_agent("doctor")
    import logging

    from hermetic.doctor import doctor as do_doctor

    logging.getLogger("clickhouse_connect").setLevel(
        logging.CRITICAL
    )  # failures are reported below

    checks = do_doctor(Path.cwd(), os.environ)
    for check in checks:
        mark = {True: "ok  ", False: "FAIL", None: "skip"}[check.ok]
        click.echo(f"{mark}  {check.name:<16} {check.detail}")
    failed = [c.name for c in checks if c.ok is False]
    if failed:
        click.echo(f"error: {len(failed)} check(s) failed: {', '.join(failed)}", err=True)
        sys.exit(1)
    click.echo("All checks passed.")


@main.command()
@click.argument("title")
@click.option("--parent", "parents", multiple=True, metavar="ID", help="Parent workspace.")
def new(title: str, parents: tuple[str, ...]) -> None:
    """Create and commit a workspace (content on stdin).

    TITLE is the question title (one line); the content is required.

    \b
    hermetic new "How often do paths change?" --parent Q0003 <<'EOF'
    We saw unusual instability in Q0003 for ...
    EOF
    """
    refuse_in_agent("new")
    from hermetic.new import new as do_new

    content = "" if sys.stdin is None or sys.stdin.isatty() else sys.stdin.read()
    click.echo(do_new(Path.cwd(), list(parents), title, content))


@main.command()
@click.argument("ws", metavar="ID")
@click.option("--resume", is_flag=True, help="Continue the existing session.")
@click.option("--name", help="Session name for a new session (default: the question title).")
def agent(ws: str, resume: bool, name: str | None) -> None:
    """Start (or --resume) the Claude Code agent of a workspace.

    A new session gets its own worktree (.claude/worktrees/<id>, branch worktree-<id>)
    that shows the repository without .hermetic/, except the workspace's own folders,
    and a `workspace` link to its workspace folder.
    """
    refuse_in_agent("agent")
    from hermetic.agent import agent as do_agent

    do_agent(Path.cwd(), ws, resume, name)


@main.command()
@click.argument("ws", metavar="[ID]", required=False)
@click.option("--status", "show_status", is_flag=True, help="Print the running server, if any.")
@click.option("--stop", is_flag=True, help="Stop the running server (the notebook is saved).")
def explore(ws: str | None, show_status: bool, stop: bool) -> None:
    """Start a live marimo session on the notebook (until Ctrl-C).

    Prints the URL and the notebook ID to send code to. The agent runs it in the
    background; results are drafts in the scratch database.
    """
    ws = resolve("explore", ws)
    if show_status and stop:
        raise HermeticError("give --status or --stop, not both")
    if show_status:
        from hermetic.explore import explore_out, own_server

        record = own_server(Path.cwd(), ws)
        if record is None:
            click.echo(f"No explore server is running for {ws}.")
            return
        click.echo(f"URL:        {record['url']}")
        click.echo(f"Notebook:   {record['notebook_id']}")
        click.echo(f"Database:   scratch_{ws.lower()}")
        click.echo(f"Artifacts:  {explore_out(ws)}")
        click.echo(f"PID:        {record['pid']}")
        return
    if stop:
        from hermetic.explore import stop_server

        cells, notebook = stop_server(Path.cwd(), ws)
        click.echo(f"Stopped. Notebook saved: {cells} cells in {notebook}.")
        return
    from hermetic.explore import explore as do_explore

    do_explore(Path.cwd(), ws, os.environ, lambda line: click.echo(line))


@main.command("open")
@click.argument("ws", metavar="ID")
@click.option("--print", "print_only", is_flag=True, help="Print the URL, do not open a browser.")
def open_(ws: str, print_only: bool) -> None:
    """Open the notebook the agent is exploring in a browser."""
    refuse_in_agent("open")
    import webbrowser

    from hermetic.open import find

    record = find(Path.cwd(), ws)
    click.echo(f"URL:      {record['url']}")
    click.echo(f"Notebook: {record['notebook']}")
    if not print_only:
        webbrowser.open(record["url"])


@main.command()
@click.argument("ws", metavar="[ID]", required=False)
@click.option("--force", is_flag=True, help="Run even with uncommitted changes (recorded).")
def run(ws: str | None, force: bool) -> None:
    """Run the committed notebook and record the run.

    Writes report.html, the artifacts, run.json, export.log and run.log to
    .hermetic/runs/<ID>/<run>/ and makes the folder read-only. Refuses uncommitted
    changes unless --force, and refuses to start when ClickHouse's query log is not
    readable (see `hermetic doctor`).

    A failed run is kept, read-only, with "status": "failed" and the stage and error in
    run.json: commit its folder too. If the notebook failed, fix it, commit and run
    again; if hermetic or the database failed, report it instead of rerunning.
    """
    ws = resolve("run", ws)
    from hermetic.run import run as do_run

    result = do_run(Path.cwd(), ws, force, os.environ)
    click.echo(f"Run:    {result.ref}")
    click.echo(f"Commit: {result.commit}")
    click.echo(f"Status: {result.status}")
    if result.status != "success":
        click.echo(
            f"error: the run failed while {result.failed_stage}: {result.error} "
            f"(see {result.folder / 'run.log'})",
            err=True,
        )
        sys.exit(1)


@main.command()
@click.argument("ws", metavar="[ID]", required=False)
def finish(ws: str | None) -> None:
    """Hand the work over to the human (run by the agent).

    Checks that everything is committed, the explore server is stopped and the latest
    run succeeded on the current notebook, then commits `hermetic: finish <ID>`.
    It can run again after the human resumes the agent.
    """
    own = agent_question()
    if own is None:
        raise HermeticError(
            "`hermetic finish` runs inside the agent's worktree: the agent calls it when done"
        )
    ws = resolve("finish", ws)
    from hermetic.finish import finish as do_finish

    done = do_finish(Path.cwd(), ws)
    branch = f"worktree-{done.ws.lower()}"
    click.echo(f"Finished: {done.ws} with run {done.ref} (commit {done.commit[:12]}).")
    click.echo(
        "Now send the human your final report: the run reference, the key numbers, and "
        "whether they match what you saw while exploring. Then stop."
    )
    click.echo(
        f"Human: review the run, then `git merge {branch}`, "
        f"or `hermetic agent {done.ws} --resume` for more."
    )

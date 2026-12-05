"""Command-line interface. The only module that prints."""

import os
import sys
from pathlib import Path

import click

from hermetic import __version__
from hermetic.errors import HermeticError

AGENT_COMMANDS = ("nb", "run", "finish")


class Group(click.Group):
    exit_code = 1

    def invoke(self, ctx: click.Context):
        try:
            return super().invoke(ctx)
        except HermeticError as exc:
            click.echo(f"error: {exc}", err=True)
            sys.exit(self.exit_code)


class NbGroup(Group):
    """`hermetic nb`: hermetic's own failures exit 2, a failing cell exits 1 (SPEC 3.4)."""

    exit_code = 2


def agent_question() -> str | None:
    from hermetic.repo import agent_question as find

    return find(Path.cwd(), os.environ)


def steering(ws: str, what: str) -> HermeticError:
    """The refusal inside an agent's worktree, written for the agent (SPEC 3.9)."""
    return HermeticError(
        f"{what} is not available inside the agent worktree of {ws}. If you are the research "
        "agent: only `hermetic nb …`, `hermetic run` and `hermetic finish` work here, for "
        f"{ws} only; work in workspace/ and, when you are done, run `hermetic finish`."
    )


def refuse_in_agent(command: str) -> None:
    ws = agent_question()
    if ws is not None:
        raise steering(ws, f"`hermetic {command}`")


def resolve(command: str, ws: str | None) -> str:
    """The workspace ID for nb, run and finish: inside an agent's worktree, its own."""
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
        the agent: hermetic nb start → nb append/replace … → nb check → commit
                   → hermetic run → commit → hermetic finish
      hermetic ps                         see what every question is doing
      hermetic nb open Q0001              watch the agent's notebook in your browser
      review the run, then either
        git merge worktree-q0001          take the work into main, or
        hermetic agent Q0001 --resume     ask the agent for more (it finishes again)

    \b
    Inside an agent's worktree only `nb …`, `run` and `finish` work, for its own
    question; the ID is left out there.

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
@click.option(
    "-a", "--all", "all_", is_flag=True, help="List every question, not only active ones."
)
def ps(all_: bool) -> None:
    """List the questions and what they are doing, like `docker ps`.

    Shows each active question (it has a worktree or a running notebook): its title,
    state (new, working, finished, merged), notebook and latest run. -a lists all.
    """
    refuse_in_agent("ps")
    from hermetic.ps import ps as do_ps
    from hermetic.ps import table

    click.echo(table(do_ps(Path.cwd(), all_)))


def kernel_checkout(ws: str) -> Path:
    """Where the kernel of <ID> runs: this checkout, or the checkout holding its live lock.

    Lets the human reach an agent's notebook (in its worktree) from the main checkout.
    """
    from hermetic import git
    from hermetic.nb import lock
    from hermetic.repo import Repo

    here = Repo.find(Path.cwd())
    if lock.read(here.workspace(ws)) is not None:
        return Path.cwd()
    main_root = git.common_dir(here.root).parent
    for found in lock.find_all(main_root):
        if found.question == ws:
            return Path(found.checkout)
    return Path.cwd()


def kernel_lock(ws: str):
    from hermetic.nb import lock
    from hermetic.repo import Repo

    return lock.require(Repo.find(kernel_checkout(ws)).workspace(ws), ws)


@main.group(cls=NbGroup)
def nb() -> None:
    """The live notebook: start it, work on its cells, check it.

    Inside an agent's worktree the question ID is left out. Elsewhere, give it as the
    argument of start/stop/open/check, or with -q ID for the other commands. Commands
    that run a cell exit 1 when the cell fails and 2 when hermetic itself fails.
    """


@nb.command("start")
@click.argument("ws", metavar="[ID]", required=False)
def nb_start(ws: str | None) -> None:
    """Start the notebook's kernel in the background; returns when it is ready.

    Runs every cell once, then prints the URL. If it is already running, prints that
    kernel instead of starting another one. Every change is saved to notebook.py.
    """
    ws = resolve("nb start", ws)
    from hermetic.nb.lifecycle import start

    found, summary = start(Path.cwd(), ws, os.environ)
    if summary.already_running:
        click.echo(f"Already running (nothing started): {ws}")
    click.echo(f"URL:       {found.url}")
    click.echo(f"Notebook:  {found.notebook}")
    click.echo(f"Database:  scratch_{ws.lower()}")
    click.echo(f"Artifacts: {found.out}")
    click.echo(f"Cells:     {summary.cells} ({summary.failed} not ok)")
    click.echo("Ready.")


@nb.command("stop")
@click.argument("ws", metavar="[ID]", required=False)
def nb_stop(ws: str | None) -> None:
    """Stop the notebook's kernel; the notebook is already saved."""
    ws = resolve("nb stop", ws)
    from hermetic.nb.lifecycle import stop

    cells = stop(kernel_checkout(ws), ws)
    click.echo(f"Stopped. Notebook saved: {cells} cells.")


@nb.command("open")
@click.argument("ws", metavar="[ID]", required=False)
@click.option("--print", "print_only", is_flag=True, help="Print the URL, do not open a browser.")
def nb_open(ws: str | None, print_only: bool) -> None:
    """Open the running notebook in the browser (--print: only print its URL)."""
    ws = resolve("nb open", ws)
    import webbrowser

    from hermetic.nb.lifecycle import open_url

    url = open_url(kernel_checkout(ws), ws)
    click.echo(f"URL: {url}")
    if not print_only:
        webbrowser.open(url)


@nb.command("check")
@click.argument("ws", metavar="[ID]", required=False)
def nb_check(ws: str | None) -> None:
    """Run the saved notebook top to bottom in a clean sandbox; record nothing.

    Prints `ok`, or the cells that failed with their errors (exit 1). Use it before
    committing for `hermetic run`.
    """
    ws = resolve("nb check", ws)
    from hermetic.nb.check import check

    ok, text = check(Path.cwd(), ws, os.environ)
    click.echo(text)
    if not ok:
        sys.exit(1)


def question_option(command):
    return click.option(
        "-q", "--question", "ws", metavar="ID", help="Question (left out in an agent worktree)."
    )(command)


def timeout_option(command):
    return click.option(
        "--timeout",
        type=float,
        default=600,
        show_default=True,
        help="Seconds before the running cell is interrupted.",
    )(command)


def kind_options(command):
    command = click.option("--md", is_flag=True, help="A markdown cell (mo.md).")(command)
    command = click.option(
        "--as", "as_", metavar="NAME", default="_df", help="With --sql: the result's name."
    )(command)
    return click.option("--sql", is_flag=True, help="A SQL cell (mo.sql through client).")(command)


def cell_kind(sql: bool, md: bool, as_: str) -> str:
    if sql and md:
        raise HermeticError("give --sql or --md, not both")
    if as_ != "_df" and not sql:
        raise HermeticError("--as only applies to --sql cells")
    return "sql" if sql else "md" if md else "python"


def stdin_code(command: str) -> str:
    code = "" if sys.stdin is None or sys.stdin.isatty() else sys.stdin.read()
    if not code.strip():
        raise HermeticError(f"give the code on stdin, e.g. hermetic nb {command} <<'PY' … PY")
    return code


def finish_cell(text: str, code: int) -> None:
    click.echo(text)
    if code:
        sys.exit(code)


@nb.command("list")
@question_option
def nb_list(ws: str | None) -> None:
    """The cells in order: ID, status, kind, first line, names defined."""
    ws = resolve("nb list", ws)
    from hermetic.nb import cells

    finish_cell(*cells.list_cells(kernel_lock(ws)))


@nb.command("show")
@click.argument("cell_id", metavar="CELL")
@question_option
def nb_show(cell_id: str, ws: str | None) -> None:
    """One cell's code and last result, without running it."""
    ws = resolve("nb show", ws)
    from hermetic.nb import cells

    finish_cell(*cells.show(kernel_lock(ws), cell_id))


@nb.command("eval")
@question_option
@timeout_option
def nb_eval(ws: str | None, timeout: float) -> None:
    """Run Python (stdin) against the notebook's variables, without creating a cell.

    Prints the value of the last expression and stdout/stderr. Nothing is saved.
    """
    ws = resolve("nb eval", ws)
    from hermetic.nb import cells

    finish_cell(*cells.eval_(kernel_lock(ws), stdin_code("eval"), timeout=timeout))


@nb.command("append")
@kind_options
@question_option
@timeout_option
def nb_append(sql: bool, as_: str, md: bool, ws: str | None, timeout: float) -> None:
    """Add a cell (code on stdin) at the end, run it, print its result.

    \b
    hermetic nb append <<'PY'
    df = client.query_df("SELECT ...")
    df
    PY
    """
    kind = cell_kind(sql, md, as_)
    ws = resolve("nb append", ws)
    from hermetic.nb import cells

    code = stdin_code("append")
    finish_cell(*cells.append(kernel_lock(ws), code, kind=kind, as_=as_, timeout=timeout))


@nb.command("insert")
@click.option("--after", metavar="CELL", help="Put the new cell after this one.")
@click.option("--before", metavar="CELL", help="Put the new cell before this one.")
@kind_options
@question_option
@timeout_option
def nb_insert(
    after: str | None,
    before: str | None,
    sql: bool,
    as_: str,
    md: bool,
    ws: str | None,
    timeout: float,
) -> None:
    """Add a cell (code on stdin) at a position, run it, print its result."""
    kind = cell_kind(sql, md, as_)
    if (after is None) == (before is None):
        raise HermeticError("give exactly one of --after CELL or --before CELL")
    ws = resolve("nb insert", ws)
    from hermetic.nb import cells

    code = stdin_code("insert --after CELL")
    finish_cell(
        *cells.insert(
            kernel_lock(ws), code, after=after, before=before, kind=kind, as_=as_, timeout=timeout
        )
    )


@nb.command("replace")
@click.argument("cell_id", metavar="CELL")
@kind_options
@question_option
@timeout_option
def nb_replace(cell_id: str, sql: bool, as_: str, md: bool, ws: str | None, timeout: float) -> None:
    """Replace a cell's code (stdin), rerun it, print its result."""
    kind = cell_kind(sql, md, as_)
    ws = resolve("nb replace", ws)
    from hermetic.nb import cells

    code = stdin_code("replace CELL")
    finish_cell(*cells.replace(kernel_lock(ws), cell_id, code, kind=kind, as_=as_, timeout=timeout))


@nb.command("move")
@click.argument("cell_id", metavar="CELL")
@click.option("--after", metavar="CELL", help="Move it after this cell.")
@click.option("--before", metavar="CELL", help="Move it before this cell.")
@question_option
def nb_move(cell_id: str, after: str | None, before: str | None, ws: str | None) -> None:
    """Move a cell."""
    if (after is None) == (before is None):
        raise HermeticError("give exactly one of --after CELL or --before CELL")
    ws = resolve("nb move", ws)
    from hermetic.nb import cells

    finish_cell(*cells.move(kernel_lock(ws), cell_id, after=after, before=before))


@nb.command("rm")
@click.argument("cell_id", metavar="CELL")
@question_option
def nb_rm(cell_id: str, ws: str | None) -> None:
    """Delete a cell."""
    ws = resolve("nb rm", ws)
    from hermetic.nb import cells

    finish_cell(*cells.rm(kernel_lock(ws), cell_id))


@nb.command("rerun")
@click.argument("cell_id", metavar="CELL")
@question_option
@timeout_option
def nb_rerun(cell_id: str, ws: str | None, timeout: float) -> None:
    """Run a cell again and print its result."""
    ws = resolve("nb rerun", ws)
    from hermetic.nb import cells

    finish_cell(*cells.rerun(kernel_lock(ws), cell_id, timeout=timeout))


@nb.group("dep", cls=NbGroup)
def nb_dep() -> None:
    """The notebook's dependencies."""


@nb_dep.command("add")
@click.argument("names", nargs=-1, required=True)
@click.option("-q", "--question", "ws", metavar="ID", help="Question (not in an agent worktree).")
def nb_dep_add(names: tuple[str, ...], ws: str | None) -> None:
    """Install packages in the running kernel and pin them in the notebook's header."""
    ws = resolve("nb dep add", ws)
    from hermetic.nb.deps import add

    click.echo(add(kernel_lock(ws), list(names)))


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

    Checks that everything is committed, the notebook is stopped (`hermetic nb stop`) and
    the latest run succeeded on the current notebook, then commits `hermetic: finish <ID>`.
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

"""Command-line interface. The only module that prints."""

import os
import sys
from pathlib import Path

import click

from hermetic import __version__
from hermetic.errors import HermeticError


class Group(click.Group):
    def invoke(self, ctx: click.Context):
        try:
            return super().invoke(ctx)
        except HermeticError as exc:
            click.echo(f"error: {exc}", err=True)
            sys.exit(1)


@click.group(cls=Group)
@click.version_option(__version__, prog_name="hermetic")
def main() -> None:
    """Research workspaces for Claude Code and traceable marimo runs."""


@main.command()
def init() -> None:
    """Create .hermetic/ and the .gitignore lines in this git repository."""
    from hermetic.init import init as do_init

    click.echo(do_init(Path.cwd()))


@main.command()
@click.argument("title")
@click.option("--parent", "parents", multiple=True, metavar="ID", help="Parent workspace.")
def new(title: str, parents: tuple[str, ...]) -> None:
    """Create and commit a workspace titled TITLE; the question content is read from stdin."""
    from hermetic.new import new as do_new

    content = "" if sys.stdin is None or sys.stdin.isatty() else sys.stdin.read()
    click.echo(do_new(Path.cwd(), list(parents), title, content))


@main.command()
@click.argument("ws", metavar="ID")
@click.option("--resume", is_flag=True, help="Continue the existing session.")
@click.option("--name", help="Session name for a new session (default: the lowercase ID).")
def agent(ws: str, resume: bool, name: str | None) -> None:
    """Start (or --resume) the Claude Code session for a workspace."""
    from hermetic.agent import agent as do_agent

    do_agent(Path.cwd(), ws, resume, name)


@main.command()
@click.argument("ws", metavar="ID")
def explore(ws: str) -> None:
    """Start a live marimo session on the workspace notebook (runs until Ctrl-C)."""
    from hermetic.explore import explore as do_explore

    do_explore(Path.cwd(), ws, os.environ, lambda line: click.echo(line))


@main.command("open")
@click.argument("ws", metavar="ID")
@click.option("--print", "print_only", is_flag=True, help="Print the URL, do not open a browser.")
def open_(ws: str, print_only: bool) -> None:
    """Open the notebook the agent is exploring in your browser."""
    import webbrowser

    from hermetic.open import find

    record = find(Path.cwd(), ws)
    click.echo(f"URL:      {record['url']}")
    click.echo(f"Notebook: {record['notebook']}")
    if not print_only:
        webbrowser.open(record["url"])


@main.command()
@click.argument("ws", metavar="ID")
@click.option("--force", is_flag=True, help="Run even with uncommitted changes (recorded).")
def run(ws: str, force: bool) -> None:
    """Run the committed notebook and record the run under .hermetic/runs/."""
    from hermetic.run import run as do_run

    result = do_run(Path.cwd(), ws, force, os.environ)
    click.echo(f"Run:    {result.ref}")
    click.echo(f"Commit: {result.commit}")
    click.echo(f"Status: {result.status}")
    if result.status != "success":
        click.echo(
            f"error: the notebook failed (exit {result.exit_code}): "
            f"see {result.folder / 'export.log'}",
            err=True,
        )
        sys.exit(1)

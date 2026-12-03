"""The `hermetic-agent` command-line interface used inside containers (README 6.2)."""

import argparse
import sys

from hermetic import __version__
from hermetic.errors import HermeticError

_PUBLIC = ("test", "submit")


def _not_implemented(args: argparse.Namespace) -> int:
    raise HermeticError(f"'hermetic-agent {args.command}' is not implemented yet")


def build_parser() -> argparse.ArgumentParser:
    """The argument parser; internal commands (`_run`, `_bootstrap`) are hidden from help."""
    parser = argparse.ArgumentParser(
        prog="hermetic-agent",
        description="Test and submit your work to Hermetic. Both commands take no arguments.",
    )
    parser.add_argument("--version", action="version", version=f"hermetic-agent {__version__}")
    commands = parser.add_subparsers(
        dest="command", metavar="{" + ",".join(_PUBLIC) + "}", required=True
    )
    commands.add_parser(
        "test",
        help="check HEAD and run it the way the host will",
        description="Check HEAD and run it the way the host will.",
    )
    commands.add_parser(
        "submit",
        help="check HEAD and submit it as the next version",
        description="Check HEAD and submit it as the next version.",
    )
    commands.add_parser("_run")
    commands.add_parser("_bootstrap")
    parser.set_defaults(handler=_not_implemented)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Entry point of `hermetic-agent`. Returns the exit code."""
    args = build_parser().parse_args(argv)
    try:
        return args.handler(args)
    except HermeticError as e:
        print(f"error: {e.message}", file=sys.stderr)
        if e.hint:
            print(f"hint: {e.hint}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130

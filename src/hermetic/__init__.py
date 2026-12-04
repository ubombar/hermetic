"""hermetic: research workspaces for Claude Code and traceable marimo runs."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("hermetic")
except PackageNotFoundError:  # pragma: no cover - running from a source tree
    __version__ = "0.0.0"

MARIMO_VERSION = "0.26.1"
MARIMO = ["uvx", f"marimo@{MARIMO_VERSION}"]

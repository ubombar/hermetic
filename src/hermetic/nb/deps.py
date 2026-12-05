"""`hermetic nb dep add`: install packages in the kernel and pin them (SPEC 3.4).

marimo's code mode does both: `ctx.packages.add(...)` installs into the sandboxed kernel's
environment and, for a sandboxed notebook, adds the pinned requirement to its PEP 723 header
(verified with marimo 0.26.1: `six` becomes `"six==1.17.0"`). When the `async with` block
exits, marimo prints one line per package: `installed <pkg>`, `failed to install <pkg>`, or
`changes saved for <pkg>; restart the kernel to use them`.
"""

import re
import tomllib
from pathlib import Path

from hermetic.errors import HermeticError
from hermetic.nb import kernel
from hermetic.nb.lock import Lock

TIMEOUT = 600.0

SCRIPT = """\
import marimo._code_mode as _cm

async with _cm.get_context() as _ctx:
    _ctx.packages.add(*{names})
"""

_HEADER = re.compile(r"^# /// script\s*$(.*?)^# ///\s*$", re.MULTILINE | re.DOTALL)
_NAME = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")


def normalize(requirement: str) -> str:
    """The PEP 503 name of a requirement (`Foo_Bar>=1` → `foo-bar`), or "" if there is none."""
    match = _NAME.match(requirement)
    return re.sub(r"[-_.]+", "-", match.group(1)).lower() if match else ""


def dependencies(source: str) -> list[str]:
    """The `dependencies` of a notebook's PEP 723 header."""
    match = _HEADER.search(source)
    if not match:
        return []
    body = "\n".join(
        line.removeprefix("#").removeprefix(" ") for line in match.group(1).splitlines()
    )
    try:
        found = tomllib.loads(body).get("dependencies", [])
    except tomllib.TOMLDecodeError:
        return []
    return [str(d) for d in found] if isinstance(found, list) else []


def outcomes(stdout: str, names: list[str]) -> dict[str, str]:
    """Each requested package's outcome from marimo's summary: installed, failed, restart."""
    found = {}
    for line in stdout.splitlines():
        line = line.strip()
        for name in names:
            if line == f"installed {name}":
                found[name] = "installed"
            elif line == f"failed to install {name}":
                found[name] = "failed"
            elif line.startswith(f"changes saved for {name};"):
                found[name] = "restart"
    return found


def validate(names: list[str]) -> list[str]:
    if not names:
        raise HermeticError("name at least one package: hermetic nb dep add NAME...")
    for name in names:
        if not normalize(name) or name != name.strip():
            raise HermeticError(f"not a package name: {name!r}")
    return names


def add(lock: Lock, names: list[str], timeout: float = TIMEOUT) -> str:
    """Install `names` in the kernel's sandbox and pin them; the report for `cli` to print."""
    names = validate(list(names))
    execution = kernel.execute(lock, SCRIPT.format(names=kernel.literal(tuple(names))), timeout)
    if execution.timed_out:
        raise HermeticError(f"installing took longer than {timeout:.0f} s: try again")
    results = outcomes(execution.stdout, names)
    if not results:
        detail = (execution.stderr.strip().splitlines() or ["no result"])[-1]
        raise HermeticError(f"marimo did not install the packages: {detail}")
    failed = [n for n in names if results.get(n, "failed") == "failed"]
    if failed:
        done = [n for n in names if n not in failed]
        prefix = f"installed {', '.join(done)}; " if done else ""
        raise HermeticError(
            f"{prefix}failed to install {', '.join(failed)}: check the name and version"
        )
    wanted = {normalize(n) for n in names}
    pinned = [d for d in dependencies(Path(lock.notebook).read_text(encoding="utf-8"))
              if normalize(d) in wanted]  # fmt: skip
    lines = []
    installed = [n for n in names if results[n] == "installed"]
    restart = [n for n in names if results[n] == "restart"]
    if installed:
        lines.append(f"installed: {', '.join(installed)}")
    if restart:
        lines.append(
            f"saved, restart the kernel to use them (hermetic nb stop, then nb start): "
            f"{', '.join(restart)}"
        )
    lines.append("pinned in notebook.py:")
    lines.extend([f'    "{d}"' for d in pinned] or ["    (nothing)"])
    return "\n".join(lines)

"""The success rule and output cleaning (README 4.6, FR-RUN-9, FR-RUN-10, SR-4).

A declared output is valid if it is a regular file (declared without a trailing '/') or a
real directory containing only regular files and directories (declared with a trailing '/').
Everything else in the output directory is removed by `clean`, never following symlinks.
"""

import stat
from dataclasses import dataclass, field
from pathlib import Path

from hermetic.errors import HermeticError
from hermetic.fsutil import Event, Walker, delete_at
from hermetic.manifest import Manifest, Output


@dataclass
class OutputReport:
    """What an output directory contains relative to the declared outputs."""

    present: list[str] = field(default_factory=list)
    """Valid declared outputs, as declared (directories with a trailing '/')."""
    missing: list[str] = field(default_factory=list)
    """Declared outputs that do not exist."""
    invalid: dict[str, str] = field(default_factory=dict)
    """Declared outputs that exist but are not valid, with the reason."""
    undeclared: list[str] = field(default_factory=list)
    """Top-most entries that are not (part of) a declared output; directories end with '/'."""
    files: list[str] = field(default_factory=list)
    """Every regular file belonging to a valid declared output, relative to the output dir."""

    @property
    def complete(self) -> bool:
        """True if every declared output exists and is valid."""
        return not self.missing and not self.invalid

    def failure(self) -> str | None:
        """A one-line description of why the outputs are not complete, or None."""
        parts = []
        if self.missing:
            parts.append("missing outputs: " + ", ".join(self.missing))
        if self.invalid:
            parts.append(
                "invalid outputs: " + ", ".join(f"{k} ({v})" for k, v in self.invalid.items())
            )
        return "; ".join(parts) or None


def succeeded(exit_code: int, report: OutputReport) -> bool:
    """The success rule: exit code 0 and every declared output present and valid."""
    return exit_code == 0 and report.complete


def _kind(mode: int) -> str:
    if stat.S_ISLNK(mode):
        return "symlink"
    if stat.S_ISDIR(mode):
        return "directory"
    if stat.S_ISREG(mode):
        return "regular file"
    return "special file"


class _Scan:
    """One pass over the output directory, optionally deleting what is not kept."""

    def __init__(self, manifest: Manifest, delete: bool) -> None:
        self.declared = {o.path: o for o in manifest.outputs}
        self.ancestors = {
            "/".join(o.path.split("/")[:i])
            for o in manifest.outputs
            for i in range(1, o.path.count("/") + 1)
        }
        self.delete = delete
        self.report = OutputReport()
        self.found: set[str] = set()
        self.inside: Output | None = None  # declared directory output being scanned
        self.inside_files: list[str] = []

    def _remove(self, event: Event) -> None:
        if self.delete:
            delete_at(event.dir_fd, event.name, event.st)

    def enter(self, walker: Walker, event: Event) -> None:
        mode = event.st.st_mode
        if self.inside is not None:
            key = str(self.inside)
            if key in self.report.invalid:
                walker.skip()
            elif stat.S_ISREG(mode):
                self.inside_files.append(event.rel)
            elif not stat.S_ISDIR(mode):
                self.report.invalid[key] = f"contains {_kind(mode)} {event.rel}"
            return
        output = self.declared.get(event.rel)
        if output is not None:
            self.found.add(event.rel)
            if output.is_dir and stat.S_ISDIR(mode):
                self.inside, self.inside_files = output, []
            elif not output.is_dir and stat.S_ISREG(mode):
                self.report.present.append(str(output))
                self.report.files.append(event.rel)
            else:
                want = "directory" if output.is_dir else "regular file"
                self.report.invalid[str(output)] = f"is a {_kind(mode)}, expected a {want}"
                walker.skip()
                self._remove(event)
        elif event.rel in self.ancestors and stat.S_ISDIR(mode):
            return
        else:
            self.report.undeclared.append(event.rel + "/" if stat.S_ISDIR(mode) else event.rel)
            walker.skip()
            self._remove(event)

    def unreadable(self, event: Event) -> None:
        if self.inside is not None:
            self.report.invalid.setdefault(
                str(self.inside), f"contains unreadable directory {event.rel}"
            )
        else:  # an unreadable ancestor directory: not usable, treat as undeclared
            self.report.undeclared.append(event.rel + "/")
            self._remove(event)

    def leave(self, event: Event) -> None:
        if self.inside is None or event.rel != self.inside.path:
            return
        key = str(self.inside)
        if key in self.report.invalid:
            self._remove(event)
        else:
            self.report.present.append(key)
            self.report.files.extend(self.inside_files)
        self.inside, self.inside_files = None, []


def _scan(out_dir: Path, manifest: Manifest, delete: bool) -> OutputReport:
    root = Path(out_dir)
    try:
        if not stat.S_ISDIR(root.lstat().st_mode):
            raise HermeticError(f"output directory {root} is not a directory")
    except FileNotFoundError as e:
        raise HermeticError(f"output directory {root} does not exist") from e
    scan = _Scan(manifest, delete)
    walker = Walker(root)
    try:
        for event in walker:
            if event.kind == "enter":
                scan.enter(walker, event)
            elif event.kind == "leave":
                scan.leave(event)
            else:
                scan.unreadable(event)
    except OSError as e:
        raise HermeticError(f"cannot inspect output directory {root}: {e}") from e
    report = scan.report
    report.missing = [str(o) for o in manifest.outputs if o.path not in scan.found]
    report.files.sort()
    return report


def evaluate(out_dir: Path, manifest: Manifest) -> OutputReport:
    """Compare `out_dir` with the manifest's declared outputs without changing anything."""
    return _scan(out_dir, manifest, delete=False)


def clean(out_dir: Path, manifest: Manifest) -> OutputReport:
    """Delete undeclared entries and invalid declared outputs from `out_dir`, in one pass.

    Returns the report as it was before deleting, so callers can tell invalid outputs from
    missing ones. Symlinks are deleted themselves; their targets are never touched.
    """
    return _scan(out_dir, manifest, delete=True)

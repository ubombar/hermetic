"""`hermetic-agent submit` (README 6.2; FR-AGENT-1, FR-AGENT-5 to FR-AGENT-8).

Runs inside the agent container, on the agent's own repository. All locations come from
`AgentPaths`, so tests can point them at temporary directories.
"""

import os
import re
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from hermetic import checks, gitops
from hermetic.errors import HermeticError
from hermetic.fsutil import delete_tree, fsync_dir
from hermetic.names import format_version

_RUNS_ENTRY_RE = re.compile(r"(?:invalid_.*_)?v([1-9][0-9]*)(?:\.tmp)?")
_DROP_ENTRY_RE = re.compile(r"v([1-9][0-9]*)\.bundle")


@dataclass(frozen=True)
class AgentPaths:
    """Locations inside the agent container (README 6.3)."""

    workspace: Path = Path("/workspace")
    history: Path = Path("/hermetic/history")
    runs: Path = Path("/hermetic/runs")
    submissions: Path = Path("/hermetic/submissions")

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "AgentPaths":
        """Defaults, overridable with HERMETIC_{WORKSPACE,HISTORY,RUNS,SUBMISSIONS}_DIR."""
        env = os.environ if environ is None else environ
        default = cls()
        return cls(
            Path(env.get("HERMETIC_WORKSPACE_DIR", default.workspace)),
            Path(env.get("HERMETIC_HISTORY_DIR", default.history)),
            Path(env.get("HERMETIC_RUNS_DIR", default.runs)),
            Path(env.get("HERMETIC_SUBMISSIONS_DIR", default.submissions)),
        )


@dataclass
class CheckResult:
    """The outcome of the submission checks on HEAD."""

    commit: str | None = None
    problems: list[str] = field(default_factory=list)


def _repo(paths: AgentPaths) -> list[str]:
    return gitops.workspace_args(paths.workspace)


def check_head(paths: AgentPaths) -> CheckResult:
    """Run the submission checks of README 6.2 on HEAD (FR-AGENT-1)."""
    result = CheckResult()
    repo = _repo(paths)
    try:
        result.commit = gitops.git([*repo, "rev-parse", "--verify", "HEAD^{commit}"]).stdout
        result.commit = result.commit.strip()
        dirty = gitops.git([*repo, "status", "--porcelain"]).stdout.splitlines()
    except HermeticError as e:
        result.problems.append(f"cannot read the git repository in {paths.workspace}: {e}")
        return result
    if dirty:
        shown = "; ".join(line.strip() for line in dirty[:10])
        more = f" (and {len(dirty) - 10} more)" if len(dirty) > 10 else ""
        result.problems.append(f"uncommitted changes: {shown}{more}; commit them first")
    with tempfile.TemporaryDirectory(prefix="hermetic-check-") as tmp:
        code = Path(tmp) / "code"
        try:
            gitops.export_tree(repo, result.commit, code)
        except HermeticError as e:
            result.problems.append(f"cannot export HEAD: {e.message}")
            delete_tree(code)
            return result
        result.problems += checks.run(code, paths.history)[1]
        delete_tree(code)
    return result


def next_version(paths: AgentPaths) -> str:
    """One more than the highest version in the drop and runs directories (FR-AGENT-5)."""
    numbers = [0]
    for directory, pattern in (
        (paths.submissions, _DROP_ENTRY_RE),
        *((paths.runs / s, _RUNS_ENTRY_RE) for s in ("waiting", "accepted", "rejected")),
    ):
        try:
            names = [p.name for p in directory.iterdir()]
        except (FileNotFoundError, NotADirectoryError):
            continue
        numbers += [int(m.group(1)) for n in names if (m := pattern.fullmatch(n))]
    return format_version(max(numbers) + 1)


@dataclass
class SubmitResult:
    """The outcome of `submit`: a version if submitted, otherwise the problems."""

    version: str | None
    commit: str | None
    problems: list[str]


def submit(paths: AgentPaths) -> SubmitResult:
    """Check HEAD and, if it passes, drop a bundle of it as `v<N>.bundle` (FR-AGENT-6, 7)."""
    checked = check_head(paths)
    if checked.problems or checked.commit is None:
        return SubmitResult(None, checked.commit, checked.problems)
    if not paths.submissions.is_dir():
        raise HermeticError(
            f"the submissions directory {paths.submissions} does not exist",
            hint="this container was not started by 'hermetic container up'; ask the researcher",
        )
    version = next_version(paths)
    final = paths.submissions / f"{version}.bundle"
    fd, tmp_name = tempfile.mkstemp(dir=paths.submissions, prefix=".submit-", suffix=".tmp")
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        gitops.git([*_repo(paths), "bundle", "create", "--quiet", str(tmp), "HEAD"])
        header = gitops.read_bundle_header(tmp)
        if gitops.single_head(header) != checked.commit:
            raise HermeticError("the bundle does not contain HEAD; was HEAD changed meanwhile?")
        _fsync_file(tmp)
        _publish(tmp, final)
        fsync_dir(paths.submissions)
    finally:
        tmp.unlink(missing_ok=True)
    return SubmitResult(version, checked.commit, [])


def _fsync_file(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _publish(tmp: Path, final: Path) -> None:
    """Give `tmp` the name `final` without ever replacing an existing file.

    A hard link fails if `final` exists; where links are unsupported (some bind mounts),
    fall back to checking and renaming.
    """
    try:
        os.link(tmp, final, follow_symlinks=False)
        return
    except FileExistsError as e:
        raise HermeticError(f"{final} appeared while submitting; run submit again") from e
    except OSError:
        pass
    if final.exists() or final.is_symlink():
        raise HermeticError(f"{final} appeared while submitting; run submit again")
    tmp.rename(final)

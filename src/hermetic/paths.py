"""The project layout (README 6.5). The only module that builds paths under `.hermetic/`."""

from dataclasses import dataclass
from pathlib import Path

from hermetic.errors import HermeticError
from hermetic.names import validate_filename, validate_relpath, validate_task, validate_version

CONFIG_NAME = ".hermetic.yml"
SECRETS_NAME = ".hermetic.secrets.env"
STATE_NAME = ".hermetic"
GITIGNORE_NAME = ".gitignore"
STATES = ("waiting", "accepted", "rejected")


@dataclass(frozen=True)
class SubmissionPaths:
    """Files inside one submission directory `runs/<state>/v<N>/`."""

    root: Path

    @property
    def bundle(self) -> Path:
        return self.root / "bundle"

    @property
    def status(self) -> Path:
        return self.root / "status.yml"

    @property
    def code(self) -> Path:
        return self.root / "code"

    @property
    def out(self) -> Path:
        return self.root / "out"

    @property
    def logs(self) -> Path:
        return self.root / "logs"

    @property
    def run_log(self) -> Path:
        return self.logs / "run.log"

    @property
    def record(self) -> Path:
        return self.root / "record.yml"


def _check_state(state: str) -> str:
    if state not in STATES:
        raise HermeticError(f"invalid submission state {state!r}")
    return state


@dataclass(frozen=True)
class Project:
    """A Hermetic project rooted at `root`."""

    root: Path

    @classmethod
    def find(cls, cwd: Path | None = None) -> "Project":
        """Return the project in `cwd` (default: the current directory), or raise (FR-INIT-4)."""
        here = Path.cwd() if cwd is None else Path(cwd)
        project = cls(here.absolute())
        if project.config_file.is_symlink():
            raise HermeticError(
                f"{project.config_file} is a symlink; Hermetic never follows symlinks",
                hint="replace it with a regular file",
            )
        missing = [
            name
            for name, ok in (
                (CONFIG_NAME, project.config_file.is_file()),
                (STATE_NAME + "/", project.state_dir.is_dir()),
            )
            if not ok
        ]
        if missing:
            raise HermeticError(
                f"not a Hermetic project: {here} has no {' and no '.join(missing)}",
                hint="run this command in the project root, or run 'hermetic init' there first",
            )
        return project

    # Files at the project root.
    @property
    def config_file(self) -> Path:
        return self.root / CONFIG_NAME

    @property
    def secrets_file(self) -> Path:
        return self.root / SECRETS_NAME

    @property
    def gitignore(self) -> Path:
        return self.root / GITIGNORE_NAME

    # Top-level state.
    @property
    def state_dir(self) -> Path:
        return self.root / STATE_NAME

    @property
    def lock_file(self) -> Path:
        return self.state_dir / "lock"

    @property
    def mirror(self) -> Path:
        return self.state_dir / "mirror.git"

    @property
    def history(self) -> Path:
        return self.state_dir / "history"

    @property
    def history_tasks(self) -> Path:
        return self.history / "tasks"

    @property
    def tasks_dir(self) -> Path:
        return self.state_dir / "tasks"

    # History.
    def history_path(self, relpath: str) -> Path:
        """The history path for a declared input such as `docs/notes.md` or `tasks/x/`."""
        validate_relpath(relpath, allow_trailing_slash=True, what="history path")
        return self.history / relpath.removesuffix("/")

    def history_task(self, task: str) -> Path:
        return self.history_tasks / validate_task(task)

    def history_submissions(self, task: str) -> Path:
        return self.history_task(task) / "submissions"

    def history_artifacts_dir(self, task: str) -> Path:
        return self.history_task(task) / "artifacts"

    def history_submission(self, task: str, version: str) -> Path:
        return self.history_submissions(task) / validate_version(version)

    def history_artifacts(self, task: str, version: str) -> Path:
        return self.history_artifacts_dir(task) / validate_version(version)

    def history_submission_tmp(self, task: str, version: str) -> Path:
        return self.history_submissions(task) / f".tmp_{validate_version(version)}"

    def history_artifacts_tmp(self, task: str, version: str) -> Path:
        return self.history_artifacts_dir(task) / f".tmp_{validate_version(version)}"

    # Tasks.
    def task_dir(self, task: str) -> Path:
        return self.tasks_dir / validate_task(task)

    def workspace(self, task: str) -> Path:
        return self.task_dir(task) / "workspace"

    def claude_dir(self, task: str) -> Path:
        return self.task_dir(task) / "claude"

    def claude_md(self, task: str) -> Path:
        return self.claude_dir(task) / "CLAUDE.md"

    def drop_dir(self, task: str) -> Path:
        return self.task_dir(task) / "submissions"

    def drop_entry(self, task: str, name: str) -> Path:
        return self.drop_dir(task) / validate_filename(name)

    def runs_dir(self, task: str) -> Path:
        return self.task_dir(task) / "runs"

    def state_root(self, task: str, state: str) -> Path:
        return self.runs_dir(task) / _check_state(state)

    def submission(self, task: str, state: str, version: str) -> SubmissionPaths:
        return SubmissionPaths(self.state_root(task, state) / validate_version(version))

    def waiting_tmp(self, task: str, version: str) -> Path:
        return self.state_root(task, "waiting") / f"{validate_version(version)}.tmp"

    def invalid_dir(self, task: str, timestamp: str, version: str) -> Path:
        name = validate_filename(f"invalid_{timestamp}_{validate_version(version)}")
        return self.state_root(task, "rejected") / name

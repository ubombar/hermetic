"""`hermetic init`: create .hermetic/, .hermetic.yml and the .gitignore lines (SPEC 3.1)."""

from pathlib import Path

from hermetic import __version__, git, templates
from hermetic.errors import HermeticError
from hermetic.nb import lock
from hermetic.repo import Repo

IGNORED = [".claude/worktrees/", "__marimo__/", lock.GITIGNORE]
SKILL = Path(".claude") / "skills" / "hermetic-coordinator" / "SKILL.md"


NEXT_STEPS = """\
Next steps:
  1. Describe your project and data in CLAUDE.md at the repo root: every agent reads it.
  2. Commit:            git add -A && git commit -m "hermetic init"
     (/hermetic-coordinator in Claude Code then helps with the steps below)
  3. Ask a question:    hermetic new "What is ...?" <<'EOF'
                        the details of the question
                        EOF
  4. Start the agent:   hermetic agent Q0001
  5. When it finishes:  review its run, then git merge worktree-q0001
                        (or hermetic agent Q0001 --resume to ask for more)

See `hermetic help` for all commands."""


def hermetic_yml() -> str:
    return (
        "# Written by `hermetic init`: the hermetic version this repository was set up with.\n"
        f'hermetic_version: "{__version__}"\n'
    )


def init(cwd: Path) -> str:
    created = ""
    if not git.is_repo(cwd):
        git.git(cwd, "init", "--quiet")
        created = "Created a git repository. "
    repo = Repo.find(cwd)
    if repo.hermetic.exists():
        if repo.config.exists():
            raise HermeticError("already initialised: .hermetic/ exists")
        repo.config.write_text(hermetic_yml(), encoding="utf-8")  # set up before .hermetic.yml
        return f"Already initialised; wrote .hermetic.yml (hermetic {__version__}): commit it."
    for folder in (repo.workspaces, repo.runs):
        folder.mkdir(parents=True)
        (folder / ".gitkeep").touch()
    repo.template.write_text(templates.claude_md_template(), encoding="utf-8")
    repo.config.write_text(hermetic_yml(), encoding="utf-8")
    add_ignores(repo.root / ".gitignore")
    add_skill(repo.root / SKILL)
    return f"{created}Initialised hermetic in {repo.root}.\n\n{NEXT_STEPS}"


def add_skill(path: Path) -> None:
    """The coordinator skill, unless the repository already has one at that path."""
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(templates.coordinator_skill(), encoding="utf-8")


def add_ignores(gitignore: Path) -> None:
    text = gitignore.read_text(encoding="utf-8") if gitignore.exists() else ""
    present = {line.strip() for line in text.splitlines()}
    missing = [line for line in IGNORED if line not in present]
    if not missing:
        return
    if text and not text.endswith("\n"):
        text += "\n"
    gitignore.write_text(text + "".join(f"{line}\n" for line in missing), encoding="utf-8")

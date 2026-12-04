"""`hermetic init`: create .hermetic/ and the .gitignore lines (SPEC 3.1)."""

from pathlib import Path

from hermetic import templates
from hermetic.errors import HermeticError
from hermetic.repo import Repo

IGNORED = [".claude/worktrees/", "__marimo__/"]


def init(cwd: Path) -> str:
    repo = Repo.find(cwd)
    if repo.hermetic.exists():
        raise HermeticError("already initialised: .hermetic/ exists")
    for folder in (repo.workspaces, repo.runs):
        folder.mkdir(parents=True)
        (folder / ".gitkeep").touch()
    repo.template.write_text(templates.claude_md_template(), encoding="utf-8")
    add_ignores(repo.root / ".gitignore")
    return "Initialised. Review and commit .hermetic/ and .gitignore."


def add_ignores(gitignore: Path) -> None:
    text = gitignore.read_text(encoding="utf-8") if gitignore.exists() else ""
    present = {line.strip() for line in text.splitlines()}
    missing = [line for line in IGNORED if line not in present]
    if not missing:
        return
    if text and not text.endswith("\n"):
        text += "\n"
    gitignore.write_text(text + "".join(f"{line}\n" for line in missing), encoding="utf-8")

"""`hermetic new`: create and commit a workspace (SPEC 3.2)."""

from pathlib import Path

from hermetic import git, templates
from hermetic.errors import HermeticError
from hermetic.repo import Repo, workspace_id


def new(cwd: Path, parents: list[str], question: str) -> str:
    repo = Repo.find(cwd)
    repo.require_init()
    if git.dirty_paths(repo.root):
        raise HermeticError("the working tree is not clean: commit or stash your changes first")
    if repo.in_claude_worktree:
        raise HermeticError(
            "inside a .claude/worktrees/ checkout: run `hermetic new` in the main checkout"
        )
    parent_ids = list(dict.fromkeys(workspace_id(p) for p in parents))
    existing = set(repo.existing_workspaces())
    for parent in parent_ids:
        if parent not in existing:
            raise HermeticError(f"parent {parent} does not exist in .hermetic/workspaces/")
    if not repo.template.is_file():
        raise HermeticError(
            ".hermetic/CLAUDE.md.template is missing: restore it from git or re-create it"
        )

    ws = repo.next_workspace_id()
    folder = repo.workspace(ws)
    folder.mkdir()
    claude_md = templates.render(
        repo.template.read_text(encoding="utf-8"),
        {
            "QUESTION_ID": ws,
            "PARENTS": ", ".join(parent_ids) if parent_ids else "none",
            "QUESTION": question,
        },
    )
    (folder / "CLAUDE.md").write_text(claude_md, encoding="utf-8")
    (folder / "notebook.py").write_text(templates.notebook(ws), encoding="utf-8")
    git.commit_paths(repo.root, repo.relative(folder), f"hermetic: new workspace {ws}")
    return ws

"""`hermetic new`: create and commit a workspace (SPEC 3.2)."""

from pathlib import Path

from hermetic import git, templates
from hermetic.errors import HermeticError
from hermetic.repo import Repo, workspace_id


def parents_note(parent_ids: list[str]) -> str:
    """The `{{PARENTS}}` text: a sentence and a blank line, or nothing without parents."""
    if not parent_ids:
        return ""
    names = (
        parent_ids[0]
        if len(parent_ids) == 1
        else ", ".join(parent_ids[:-1]) + " and " + parent_ids[-1]
    )
    return (
        f"This question is derived from the work on {names}: read their `CLAUDE.md` and "
        "their runs in `.hermetic/runs/` first.\n\n"
    )


def new(cwd: Path, parents: list[str], title: str, content: str) -> str:
    title = title.strip()
    if not title or any(c in title for c in "\n\r\0"):
        raise HermeticError("the question title must be one non-empty line of text")
    if not content.strip():
        raise HermeticError(
            "the question content is empty: give it on stdin, e.g. hermetic new \"Title\" <<'EOF'"
        )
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
            "QUESTION_TITLE": title,
            "PARENTS": parents_note(parent_ids),
            "QUESTION_CONTENT": content.strip("\n"),
        },
    )
    (folder / "CLAUDE.md").write_text(claude_md, encoding="utf-8")
    (folder / "notebook.py").write_text(templates.notebook(ws), encoding="utf-8")
    git.commit_paths(repo.root, repo.relative(folder), f"hermetic: new workspace {ws}")
    return ws

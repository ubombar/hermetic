"""Package templates and `{{NAME}}` rendering."""

import re
from importlib.resources import files

PLACEHOLDER = re.compile(r"\{\{([A-Z_]+)\}\}")


def load(name: str) -> str:
    return (files("hermetic") / "templates" / name).read_text(encoding="utf-8")


def render(text: str, values: dict[str, str]) -> str:
    """Replace known placeholders in one pass, so substituted text is never re-scanned."""
    return PLACEHOLDER.sub(lambda m: values.get(m.group(1), m.group(0)), text)


def claude_md_template() -> str:
    return load("CLAUDE.md.template")


def coordinator_skill() -> str:
    return load("coordinator-skill.md")


def notebook(ws: str) -> str:
    return render(load("notebook.py.template"), {"QUESTION_ID": ws})

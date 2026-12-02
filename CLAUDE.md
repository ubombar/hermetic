# Hermetic: rules for coding agents

Hermetic is a small CLI that gives autonomous research agents isolated environments and controls how their results get published. The specification is in `docs/`:

| Document | Role |
|---|---|
| `docs/README.md` | What Hermetic is and its exact interface. **Frozen**: never change it without the researcher's approval. |
| `docs/REQUIREMENTS.md` | Numbered requirements (FR-, SR-, NFR-, AS-). Approved. |
| `docs/DESIGN.md` | How it is implemented: modules, algorithms, file formats, implementation plan. |
| `docs/archive/` | Superseded versions. Do not use. |

## Rules

- The docs are the source of truth. When code and docs disagree, the code is wrong. If the docs are wrong or silent, record the decision in `docs/DESIGN.md` section 12 and tell the coordinator.
- Reference requirement IDs in tests (test names or docstrings) so coverage can be traced.
- Every change comes with tests. `uv run pytest` and `uv run ruff check` must pass before a change is considered done. Tests needing Docker are marked `docker`.
- Follow the module boundaries of `docs/DESIGN.md` section 3: only `cli.py` and `agent_cli.py` print or parse arguments; only `paths.py` builds paths under `.hermetic/`; all host git calls go through `gitops.py`; all Docker calls go through `docker.py`.
- Keep it simple: standard library first; the only runtime dependency is PyYAML.
- Never run git inside a task workspace from host code (SR-5). Never follow symlinks when handling agent-produced files (SR-4).
- Never print, log or commit secrets.

## Commands

| Task | Command |
|---|---|
| Install dependencies | `uv sync` |
| Run unit tests | `uv run pytest -m "not docker"` |
| Run all tests | `uv run pytest` |
| Lint | `uv run ruff check` |
| Build the image | `docker build -t hermetic-agent:dev -f docker/Dockerfile .` |

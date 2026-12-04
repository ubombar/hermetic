# Hermetic: rules for coding agents

Hermetic sets up one folder per research task for Claude Code agents (it only writes their environment; it never starts Claude Code), runs each task's `main.py` in a clean environment with only declared inputs, records provenance, and shares accepted tasks read-only.

- **Docs are the source of truth:** `docs/README.md` (what and why), `docs/REQUIREMENTS.md` (IDs used in code and tests), `docs/DESIGN.md` (how). Do not change README or REQUIREMENTS without the researcher. Record every decision the docs leave open in DESIGN section 9 (date, item, decision).
- `docs/archive/` and the `archive/container-agent` branch are a retired design: do not reuse.
- **Commands:** `uv sync`, `uv run pytest`, `uv run ruff check`, `uv run ruff format`.
- **Module boundaries** (DESIGN section 2, `src/hermetic/`): `errors`, `names`, `project` (the only place paths under `.hermetic/` are built; root discovery; lock), `config`, `fsutil` (never follows symlinks), `manifest`, `meta`, `settings`, `links`, `run`, `commands` (one function per command, agent restrictions), `cli` (the only module that prints), `templates/` (packaged with the wheel).
- Standard library plus PyYAML only. Errors are `HermeticError(message, hint)`.
- Tests: unit tests per module and end-to-end tests (AS-1 to AS-6) with real uv and git in `tmp_path`; put requirement IDs in test names or docstrings.
- Never run `hermetic init` or create `.hermetic/` in this repository; use temporary directories. Never run git inside a workspace except in `hermetic new` (SR-3).

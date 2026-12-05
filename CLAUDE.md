# hermetic: rules for coding agents

hermetic gives each research question a workspace (`CLAUDE.md` + marimo notebook), starts a Claude Code session for it in its own git worktree, and turns a committed notebook into an immutable run record (`report.html`, artifacts, `run.json`) backed by ClickHouse's query log.

- **Docs:** `docs/SPEC.md` is the source of truth; do not change it without the researcher. Record every decision the spec leaves open in `docs/DECISIONS.md` (date, item, decision). `README.md` is the project's front page (install, use); `docs/DEVELOPMENT.md` covers tests and the manual checks.
- Earlier designs (git history before v0.4.0, `archive/*` branches) are retired: do not reuse.
- **Commands:** `uv sync`, `uv run pytest`, `uv run ruff check`, `uv run ruff format`. End-to-end tests need ClickHouse (see `docs/DEVELOPMENT.md`) and are skipped without `HERMETIC_CLICKHOUSE_USER`.
- **Modules** (`src/hermetic/`): one per command (`init`, `new`, `agent`, `run`, `finish`, `doctor`, `ps`; `help` lives in `cli`), the `nb` package for `hermetic nb` (`lock`, `kernel`, `result` shared; `lifecycle`, `cells`, `check`, `deps`), plus `git` (git CLI via subprocess), `clickhouse`, `templates`, `repo` (layout under `.hermetic/` and IDs), `errors`, and `cli` (click; the only module that prints, except `explore`'s `echo` callback). Templates are package data in `src/hermetic/templates/`.
- Dependencies: `click`, `clickhouse-connect`, `websockets`. marimo is never a dependency: always `uvx marimo@0.26.1` via `hermetic.MARIMO`.
- Errors are `HermeticError(message)`, one line saying what to do.
- Do not change the `claude` command lines in `agent.py` (SPEC §7, verified behaviour).
- Tests use throwaway git repos in `tmp_path`; put SPEC section or DoD numbers in docstrings. Never run `hermetic init` in this repository.

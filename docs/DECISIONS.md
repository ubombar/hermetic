# Decisions

Points `docs/SPEC.md` leaves open, decided while implementing v0. Newest last.

| Date | Item | Decision |
|---|---|---|
| 2026-12-04 | Old design | The local-agent design (tasks, `main.py`, accept/reject, sharing) is retired: it remains in git history before v0.4.0 (and on the local branch `archive/local-agent`). |
| 2026-12-04 | Templates | The default `CLAUDE.md.template` and `notebook.py` live only in `src/hermetic/templates/` (package data); SPEC §6 points there instead of repeating them. |
| 2026-12-04 | Notebook helper, plain `marimo edit` | The helper cell runs `CREATE DATABASE IF NOT EXISTS <HERMETIC_DB>` before connecting with that database, so opening the notebook without hermetic (SPEC §6.2) works even when `scratch_<id>` was never created. The statement is tagged like any other query. |
| 2026-12-04 | `tables_read` | Excludes the run database and the `system` database. clickhouse-connect's own connection queries (`SELECT currentDatabase()`, `SHOW DATABASES`) read `system.one`/`system.databases` with the run's `log_comment`; they stay in `queries`. |
| 2026-12-04 | `queries` | One entry per query: a `QueryStart` row is dropped when the same `query_id` has a later row (`QueryFinish` or an exception); a query that never ended keeps its `QueryStart` row. `event_time` is the query start time, UTC, whole seconds. Query log rows are read from one minute before the run started. |
| 2026-12-04 | `tables_created` | `rows` is `count()`; `null` if counting fails (for example a broken view). |
| 2026-12-04 | `forced` | `true` only when `--force` was given and the tree was dirty; `--force` on a clean tree records `false`. |
| 2026-12-04 | `files` | Regular files only; symlinks under `artifacts/` are neither hashed nor made read-only. `export.log` and `run.json` are not hashed. |
| 2026-12-04 | Run failure modes | ClickHouse is contacted before the run folder is created, so a bad connection leaves nothing behind. A missing `uvx` is recorded as exit code 127 in a failed run. |
| 2026-12-04 | `dirty_paths` | From `git status --porcelain=v1 -z --untracked-files=all`: individual untracked files, the new path for renames. |
| 2026-12-04 | `hermetic new` in a worktree | Detected by the repo root path containing `.claude/worktrees`. |
| 2026-12-04 | `hermetic agent` location | Refuses to run inside a `.claude/worktrees/` checkout and execs from the repo root of the current checkout. |
| 2026-12-04 | `hermetic explore` process | marimo runs in its own process group with output to `<tmp>/hermetic/<ID>/marimo.log`; SIGINT, SIGTERM and SIGHUP stop the whole group (a background job may have SIGINT ignored, and an agent stops it with `kill`). The notebook ID is found in `pair list` by notebook path and port. The URL wait allows 300 s because the first start builds the sandbox. |
| 2026-12-04 | Workspace IDs | Accepted case-insensitively (`q0001` → `Q0001`), otherwise must match `Q` + 4 digits. |
| 2026-12-04 | `hermetic agent` and ClickHouse | `agent` (new and `--resume`) refuses to start Claude unless `HERMETIC_CLICKHOUSE_USER` is set and `HERMETIC_CLICKHOUSE_PORT`, if set, is a number. It does not connect: the server may legitimately be down when the session starts. |
| 2026-12-04 | `hermetic open` | New command (SPEC 3.6, researcher's request). The record is keyed by workspace ID in the temp dir like `HERMETIC_OUT`, so two repositories exploring the same ID at once overwrite each other's record; `open` then refuses the other repository's server instead of opening it. |
| 2026-12-05 | `hermetic new` title and content | SPEC 3.2 changed at the researcher's request: `TITLE` is a required argument and empty stdin content is an error. Placeholders are now `{{QUESTION_TITLE}}`, `{{QUESTION_CONTENT}}` and `{{PARENTS}}` (a sentence naming the parents, or nothing); `{{QUESTION}}` is gone, so a repository's existing `.hermetic/CLAUDE.md.template` from v0.4.x must be updated by hand. The default template is shortened to role, how hermetic works, rules, then `# Question: <title>`; `hermetic agent` takes the session title from that line. |
| 2026-12-05 | Agent rules | Project context and accepted findings go in the research repo's root `CLAUDE.md`, which Claude Code loads in every worktree; there is no separate context file. The agent reads only its own and its parents' workspaces and runs in `.hermetic/` (a rule, not enforced). Before raising a question (a noted assumption or an Open question) it checks the earlier findings named in the root `CLAUDE.md`. Every cell's code stays hidden (marimo 0.26.1 `create_cell` defaults to `hide_code=True`). |

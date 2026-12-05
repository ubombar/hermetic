# Developing hermetic

The specification is [`SPEC.md`](SPEC.md); decisions made while implementing it are in
[`DECISIONS.md`](DECISIONS.md). Rules for coding agents working on this repository are in
[`../CLAUDE.md`](../CLAUDE.md).

## Layout

| Path | What |
|---|---|
| `src/hermetic/cli.py` | click entry point; the only module that prints |
| `src/hermetic/{init,new,agent,run,finish,doctor,ps}.py` | one module per command |
| `src/hermetic/nb/` | `hermetic nb`: `lock`, `kernel`, `result` (shared), `lifecycle` (start/stop/open), `cells`, `check`, `deps` |
| `src/hermetic/{git,clickhouse,repo,templates,errors}.py` | git CLI, ClickHouse calls, `.hermetic/` layout and IDs, template rendering, errors |
| `src/hermetic/templates/` | default `CLAUDE.md.template` and `notebook.py.template` (package data) |
| `tests/` | unit tests per module, `test_e2e.py` for SPEC §9 |

## Tests

```bash
uv sync
uv run ruff check && uv run ruff format --check
uv run pytest -m "not e2e"                       # unit tests, no services needed
```

The end-to-end tests (SPEC §9, items 1–8) need a ClickHouse server, uv and network access
(the notebook sandbox installs packages). Start a throwaway server and run them:

```bash
docker run -d --name hermetic-ch -p 18123:8123 \
  -e CLICKHOUSE_USER=hermetic -e CLICKHOUSE_PASSWORD=hermetic \
  -e CLICKHOUSE_DEFAULT_ACCESS_MANAGEMENT=1 clickhouse/clickhouse-server
HERMETIC_CLICKHOUSE_PORT=18123 HERMETIC_CLICKHOUSE_USER=hermetic \
  HERMETIC_CLICKHOUSE_PASSWORD=hermetic uv run pytest
docker rm -f hermetic-ch
```

Without `HERMETIC_CLICKHOUSE_USER` the end-to-end tests are skipped.

The `hermetic nb` tests that need a real marimo server (SPEC §9.11; no ClickHouse, the
connection check is replaced) run only when asked, and take about two minutes:

```bash
HERMETIC_LIVE_MARIMO=1 uv run pytest -m "not e2e"
```

## Manual check: `hermetic agent` and `hermetic nb` (SPEC §9.10)

These need Claude Code and a live marimo server, so they are checked by hand. Use a throwaway
repo and the ClickHouse variables above. Keep it out of `/tmp`: there Claude Code loads
neither the repo's `CLAUDE.md` nor nested ones (seen 2026-12-05).

```bash
mkdir ~/h-check && cd ~/h-check
hermetic init && git add -A && git commit -qm "hermetic init"    # init runs git init
echo "Use system.numbers." | hermetic new "Count the rows up to 1000"   # Q0001
```

`hermetic doctor`, from the repo root: every line is `ok` (on a server without query logging,
`query log read` is `FAIL` and the command exits 1). It leaves the database `hermetic_doctor`
behind, empty.

`hermetic nb`, from the repo root, with ClickHouse (the live tests cover the rest without it):

1. `hermetic nb start Q0001` returns after the first start (the sandbox is built once), with
   `URL`, `Notebook`, `Database: scratch_q0001`, `Artifacts`, `Cells: 2 (0 not ok)` and
   `Ready.`; a second `nb start Q0001` says it is already running.
2. `echo 'client.command("SELECT currentDatabase()")' | hermetic nb eval -q Q0001` prints
   `scratch_q0001`.
3. `printf 'SELECT number FROM system.numbers LIMIT 50' | hermetic nb append --sql --as nums -q Q0001`
   prints a table of 10 rows with `(50 rows in total, 10 shown)`.
4. `git status --porcelain` is empty (the lock is ignored); `hermetic ps` shows Q0001 with its
   notebook running.
5. `hermetic nb open Q0001` opens the notebook in the browser, with the new SQL cell.
6. `hermetic nb stop Q0001` prints `Stopped. Notebook saved: 3 cells.`; no `marimo` process
   is left (`pgrep -f marimo`), and `hermetic nb list -q Q0001` says it is not running.

`hermetic agent`:

Start it from a real terminal: the first time in a repo, Claude Code asks you to trust the
folder, and it refuses to start without a terminal to ask in.

1. `hermetic agent Q0001` (from the repo root) opens Claude Code; its first turn is
   "Read .hermetic/workspaces/Q0001/CLAUDE.md first, then begin."
2. `.claude/worktrees/q0001` exists on branch `worktree-q0001`; the session appears as
   `Q0001 · Count the rows up to 1000` on claude.ai with Remote Control on;
   `echo $HERMETIC_QUESTION` in the session's shell prints `Q0001`.
3. The agent's view: in the session, `ls -A` shows the repo, `workspace` and a `.hermetic/`
   that contains only `workspaces/Q0001`; `ls workspace/` shows `CLAUDE.md` and
   `notebook.py`; `hermetic new x <<< y` is refused with the message for the agent, and
   `hermetic nb start` (no ID) starts its own notebook.
4. Quit Claude Code. `hermetic agent Q0001` now fails with "worktree for Q0001 already exists,
   use --resume".
5. `hermetic agent Q0001 --resume` continues the same conversation, with the same name.
6. `hermetic agent Q0002 --resume` (no worktree) fails with "no worktree for Q0002, run
   without --resume".

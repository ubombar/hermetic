# Developing hermetic

The specification is [`SPEC.md`](SPEC.md); decisions made while implementing it are in
[`DECISIONS.md`](DECISIONS.md). Rules for coding agents working on this repository are in
[`../CLAUDE.md`](../CLAUDE.md).

## Layout

| Path | What |
|---|---|
| `src/hermetic/cli.py` | click entry point; the only module that prints |
| `src/hermetic/{init,new,agent,explore,open,run}.py` | one module per command |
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

## Manual check: `hermetic agent` and `hermetic explore` (SPEC §9.9)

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

`hermetic explore`, from the repo root (or a worktree):

1. `hermetic explore Q0001` prints `URL`, `Notebook` (`nb-…`), `Database: scratch_q0001`, the
   artifacts folder, the `pair execute` command and `Ready.`, then keeps running.
2. In another terminal: `uvx marimo@0.26.1 pair list` shows the notebook with that ID.
3. If your marimo config has `auto_instantiate = false`, run the cells first (code mode `ctx.run_cell`). Then `echo 'print(client.command("SELECT currentDatabase()"))' | uvx marimo@0.26.1 pair execute --notebook <NB_ID> --file -`
   prints `scratch_q0001`.
4. `git status --porcelain` is empty (nothing written into the repo).
5. `hermetic open Q0001` opens the same URL in the browser.
6. `hermetic explore Q0001 --status` prints the same URL, notebook ID and the PID.
7. `hermetic explore Q0001 --stop` prints `Stopped. Notebook saved: 2 cells in …`; the first
   terminal's command has exited, `pair list` no longer shows the notebook, no `marimo`
   process is left (`pgrep -f marimo`), and `hermetic open Q0001` says no explore server is
   running. Ctrl-C in the first terminal does the same.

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
   `notebook.py`; `hermetic new x <<< y` is refused with the message for the agent.
4. Quit Claude Code. `hermetic agent Q0001` now fails with "worktree for Q0001 already exists,
   use --resume".
5. `hermetic agent Q0001 --resume` continues the same conversation, with the same name.
6. `hermetic agent Q0002 --resume` (no worktree) fails with "no worktree for Q0002, run
   without --resume".

# hermetic

hermetic gives each piece of research work an ID, a folder with a `CLAUDE.md` and a marimo
notebook, and a Claude Code session in its own git worktree; and it turns a committed notebook
into an immutable, traceable run (HTML report, artifacts, and a `run.json` manifest of the
commit, SQL, ClickHouse tables and file hashes).

The specification is [`docs/SPEC.md`](SPEC.md). Decisions made while implementing it are in
[`docs/DECISIONS.md`](DECISIONS.md).

## Install

```bash
uv tool install /path/to/hermetic      # or: uv tool install git+<repo url>
```

hermetic needs `git`, `uv` (marimo is run as `uvx marimo@0.26.1`), Claude Code (`claude`) for
`hermetic agent`, and a ClickHouse server reachable over HTTP:

```bash
export HERMETIC_CLICKHOUSE_HOST=localhost      # default
export HERMETIC_CLICKHOUSE_PORT=8123           # default (HTTP port)
export HERMETIC_CLICKHOUSE_USER=...            # required
export HERMETIC_CLICKHOUSE_PASSWORD=...        # may be empty
```

## Use

```bash
cd my-research-repo
hermetic init                    # then review and commit .hermetic/ and .gitignore
hermetic new <<EOF
# How often do paths change per pair?
EOF                              # prints Q0001 and commits the workspace
hermetic agent Q0001             # Claude Code in .claude/worktrees/q0001 (run it in tmux)
hermetic agent Q0001 --resume    # continue the same session later
```

To watch the agent's notebook live, run `hermetic open Q0001` from the repo (main checkout or
worktree) while the agent's `hermetic explore` is running: it opens the notebook in your
browser (`--print` only prints the URL).

Inside its session the agent runs `hermetic explore Q0001` in the background, works in the
notebook through `uvx marimo@0.26.1 pair execute`, commits, and finishes with
`hermetic run Q0001`. Runs land in `.hermetic/runs/Q0001/<run>/`, read-only. hermetic never
commits runs; commit them (on the worktree branch, then merge) like any other file.

## Development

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
repo and the ClickHouse variables above.

```bash
mkdir /tmp/h && cd /tmp/h && git init -q && git commit -q --allow-empty -m init
hermetic init && git add -A && git commit -qm "hermetic init"
echo "# Count the rows of system.numbers up to 1000" | hermetic new        # Q0001
```

`hermetic explore`, from the repo root (or a worktree):

1. `hermetic explore Q0001` prints `URL`, `Notebook` (`nb-…`), `Database: scratch_q0001`, the
   artifacts folder and the `pair execute` command, then keeps running.
2. In another terminal: `uvx marimo@0.26.1 pair list` shows the notebook with that ID.
3. `echo 'print(client.command("SELECT currentDatabase()"))' | uvx marimo@0.26.1 pair execute --notebook <NB_ID> --file -`
   prints `scratch_q0001`.
4. `git status --porcelain` is empty (nothing written into the repo).
5. `hermetic open Q0001` opens the same URL in the browser.
6. Ctrl-C in the first terminal stops the server: `pair list` no longer shows it, and
   `hermetic open Q0001` says no explore server is running.

`hermetic agent`:

Start it from a real terminal: the first time in a repo, Claude Code asks you to trust the
folder, and it refuses to start without a terminal to ask in.

1. `hermetic agent Q0001` (from the repo root) opens Claude Code; its first turn is
   "Read .hermetic/workspaces/Q0001/CLAUDE.md first, then begin."
2. `.claude/worktrees/q0001` exists on branch `worktree-q0001`; the session appears as
   `q0001` on claude.ai with Remote Control on; `echo $HERMETIC_QUESTION` in the session's
   shell prints `Q0001`.
3. Quit Claude Code. `hermetic agent Q0001` now fails with "worktree for Q0001 already exists,
   use --resume".
4. `hermetic agent Q0001 --resume` continues the same conversation, still named `q0001`.
5. `hermetic agent Q0002 --resume` (no worktree) fails with "no worktree for Q0002, run
   without --resume".

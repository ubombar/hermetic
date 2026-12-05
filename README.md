<div align="center">

# hermetic

**Traceable research with AI agents.**
Every number an agent reports comes with the commit, the SQL and the hashes that produced it.

**[🌐 hermetic.tools](https://hermetic.tools)** · [Latest release](https://github.com/ubombar/hermetic/releases/latest) · [Quickstart](#quickstart) · [Specification](docs/SPEC.md)

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)
[![Status: alpha](https://img.shields.io/badge/status-alpha-orange.svg)](#status)
[![Claude Code](https://img.shields.io/badge/agents-Claude%20Code-d97757.svg)](https://claude.com/claude-code)
[![marimo](https://img.shields.io/badge/notebooks-marimo-1c7ed6.svg)](https://marimo.io)
[![ClickHouse](https://img.shields.io/badge/data-ClickHouse-faff69.svg)](https://clickhouse.com)

</div>

---

AI agents are good at exploring data. They are bad at leaving a trail. A figure in a chat
transcript can't be traced to the code, the query or the data it came from, so it can't be
trusted, cited or reproduced.

**hermetic** fixes that with two small ideas:

1. **Workspaces.** Every research question gets an ID (`Q0001`), its own git worktree, a
   `CLAUDE.md` brief, a [marimo](https://marimo.io) notebook, and a
   [Claude Code](https://claude.com/claude-code) session you can follow from your terminal,
   claude.ai or the Claude apps.
2. **Runs.** When the agent is done exploring, `hermetic run` executes the *committed*
   notebook from scratch and freezes the result: the HTML report, every artifact it wrote,
   and a `run.json` manifest with the commit, every SQL query, the tables read and created,
   and a SHA-256 for every file. Only numbers from a run may be cited.

Exploration stays fast and messy. Results stay honest.

## Highlights

- 🧪 **One command per question.** `hermetic new` turns a question (title + content on stdin) into a committed
  workspace. `hermetic agent` starts a named Claude Code session in its own worktree, with
  Remote Control on.
- 🙈 **The agent sees only its own question.** Its worktree is your repository without
  `.hermetic/`, plus a `workspace/` link to its own folder: no other questions, no other
  runs. Inside it, only `nb …`, `run` and `finish` work.
- 📓 **One command per notebook step.** `hermetic nb append <<'PY' … PY` adds a cell, runs it
  and prints its result as text: tables, markdown, errors, the cells that reran. The agent
  never touches marimo's internals, every cell's code is hidden, and long cells time out.
- 🔁 **Hand over, review, resume.** The agent ends with `hermetic finish`; you merge its
  branch, or resume it with more to do and it finishes again.
- 🔍 **Provenance from the database itself.** Every query is tagged with
  `log_comment = "Q0001/<run>"`, and `run.json` is built from ClickHouse's
  `system.query_log`: nothing relies on the agent reporting honestly.
- 🧊 **Immutable runs.** A run executes the committed notebook in a clean
  `--sandbox`
  environment, writes into a fresh database (`run_q0001_r7f3a2`), and is made read-only.
  Failed runs are kept, not hidden.
- 🧹 **Scratch vs. official.** Exploring writes to `scratch_q0001` and a temp folder, so the
  repository stays clean. Runs refuse to start on uncommitted changes, unless you
  `--force` it, and then the dirty paths are recorded.
- 👀 **Watch the agents work.** `hermetic ps` lists every question and its state, like
  `docker ps`; `hermetic nb open Q0001` opens the live notebook an agent is editing.
- 🪶 **Small and boring on purpose.** Plain git, plain files, about 2,600 lines of Python.
  No server, no database of its own, no lock-in: everything hermetic writes is a folder in
  your repo.

## How it works

```mermaid
flowchart LR
    Q["question<br/>(title + stdin)"] -->|hermetic new| W["workspace Q0001<br/>CLAUDE.md + notebook.py<br/>(committed)"]
    W -->|hermetic agent| A["Claude Code session<br/>worktree-q0001"]
    A -->|hermetic nb start / append / replace| E["live marimo notebook<br/>scratch_q0001"]
    E -->|agent commits| C["committed notebook"]
    C -->|hermetic run| R["run Q0001/r7f3a2<br/>report.html · artifacts/ · run.json<br/>read-only"]
    R -->|hermetic finish| F["handed over"]
    F -->|you review & merge| M["main"]
    F -->|hermetic agent --resume| A
```

## Quickstart

**Requirements:** git, [uv](https://docs.astral.sh/uv/), [Claude Code](https://claude.com/claude-code),
and a ClickHouse server reachable over HTTP. marimo is fetched on demand with `uvx`.

```bash
uv tool install git+https://github.com/ubombar/hermetic
```

Tell hermetic where ClickHouse is (put these in your `~/.zshrc` or `~/.bashrc`):

```bash
export HERMETIC_CLICKHOUSE_HOST=localhost   # default
export HERMETIC_CLICKHOUSE_PORT=8123        # HTTP port, default
export HERMETIC_CLICKHOUSE_USER=me
export HERMETIC_CLICKHOUSE_PASSWORD=...
```

Then, in your research folder (hermetic runs `git init` if it is not a git repository yet):

```bash
hermetic init                        # creates .hermetic/, .hermetic.yml and .gitignore lines
hermetic doctor                      # checks uv, marimo, claude and ClickHouse access
$EDITOR CLAUDE.md                    # describe your project and data: every agent reads it
git add -A && git commit -m "hermetic init"

hermetic new "What is the 100th prime number?" <<'EOF'   # prints Q0001, commits it
Count the primes in system.numbers; a sieve is fine.
EOF

hermetic agent Q0001                 # session "Q0001 · What is the 100th prime number?"
```

The agent works in `workspace/` (its own worktree, where the rest of `.hermetic/` is not
visible): it starts its notebook (`hermetic nb start`), builds it cell by cell
(`hermetic nb append`, `replace`, …), checks it (`hermetic nb check`), commits, runs
`hermetic run`, commits the run, calls `hermetic finish` and reports back with the run
reference. Meanwhile you can watch:

```bash
hermetic ps                                  # every active question and its state
hermetic nb open Q0001                       # the agent's live notebook in your browser
```

Then you review the run, and either merge or ask for more:

```bash
git merge worktree-q0001                     # take the work into main
hermetic agent Q0001 --resume                # or: continue the session, it finishes again
```

`hermetic help` shows the whole workflow and every command.

## What a run looks like

```text
.hermetic/runs/Q0001/r7f3a2/        read-only
├── report.html                    the notebook, rendered by marimo
├── export.log                     stdout/stderr of the run
├── artifacts/                     everything the notebook wrote: csv, png, parquet, …
│   ├── summary.csv
│   └── plot.png
└── run.json                       the manifest
```

```json
{
  "ref": "Q0001/r7f3a2",
  "status": "success",
  "commit": "a1b2c3d…",
  "question_commit": "9f8e7d6…",
  "forced": false,
  "clickhouse": { "host": "localhost", "port": 8123, "user": "me", "database": "run_q0001_r7f3a2" },
  "tables_read": ["market.sp500", "macro.fed_funds"],
  "tables_created": [{ "name": "run_q0001_r7f3a2.yearly", "rows": 72 }],
  "queries": [
    { "query": "CREATE OR REPLACE TABLE yearly AS SELECT …", "type": "QueryFinish",
      "event_time": "2026-12-05T09:12:10Z", "duration_ms": 412, "read_rows": 2392, "exception": null }
  ],
  "files": {
    "report.html": "sha256:…",
    "artifacts/summary.csv": "sha256:…",
    "artifacts/plot.png": "sha256:…"
  }
}
```

The full schema is in [SPEC §5](docs/SPEC.md#5-runjson).

## Commands

| Command | What it does |
|---|---|
| `hermetic init` | Create `.hermetic/` (template, workspaces, runs), `.hermetic.yml` (the hermetic version) and the `/hermetic-coordinator` Claude Code skill (if missing), and ignore `.claude/worktrees/` and `__marimo__/`; runs `git init` if needed. Never commits. |
| `hermetic new TITLE [--parent ID]… < content` | Create the next workspace from the question title and its content on stdin (required), render its `CLAUDE.md` and notebook, commit. |
| `hermetic agent ID [--name NAME]` | Prepare the workspace's worktree (only its own workspace visible, `workspace/` link) and start its Claude Code session there, with Remote Control. |
| `hermetic agent ID --resume` | Continue the same session later. |
| `hermetic ps [-a]` | Every active question (worktree or running notebook): title, state (new, working, finished, merged), notebook, latest run. `-a` lists all. |
| `hermetic nb start` / `stop` | Start the question's notebook kernel in the background (runs every cell, prints the URL) / stop it (the notebook is always saved). |
| `hermetic nb open [--print]` | Open the running notebook in your browser, from the main checkout or the agent's worktree. |
| `hermetic nb list` / `show CELL` | The cells (ID, status, kind, first line, names) / one cell's code and last result. |
| `hermetic nb append` / `insert --after CELL` / `replace CELL` `< code` | Add or replace a cell (Python; `--sql [--as NAME]`; `--md`), run it, print its result. |
| `hermetic nb move` / `rm` / `rerun CELL` | Move, delete, run again. |
| `hermetic nb eval < code` | Look at the notebook's variables without creating a cell. |
| `hermetic nb check` | Run the saved notebook top to bottom in a clean sandbox; `ok` or the failing cells. |
| `hermetic nb dep add NAME…` | Install packages and pin them in the notebook's header. |
| `hermetic run [ID] [--force]` | The official run: execute the committed notebook, record `run.json`, make the run read-only. Checks the query log first; a run that fails is still recorded, with the stage and error. |
| `hermetic doctor` | Check git, uv, marimo, claude and ClickHouse (login, query log, writing a database) before starting agents; reports every problem at once. |
| `hermetic finish [ID]` | The agent hands over: checks the notebook is stopped, everything is committed and the latest run matches the notebook, commits `hermetic: finish ID`. |
| `hermetic help [COMMAND]` | The workflow overview, or one command's details. |

`nb` commands take the question as `ID` (start, stop, open, check) or `-q ID` (the rest);
inside an agent's worktree it is left out, and every other command refuses with a message
that tells the agent what to do instead. A command that runs a cell exits 0 when the cell
is `ok`, 1 when it failed, 2 when hermetic itself failed.

## The notebook contract

hermetic generates a notebook whose first cell connects to ClickHouse and tags every query.
The agent follows a few rules, written into its `CLAUDE.md`:

- All queries go through the generated `client` (or `mo.sql(..., engine=client)`), so they
  show up in `run.json`.
- Unqualified tables land in `HERMETIC_DB` (scratch while exploring, the run's own database
  in a run). Source tables are always fully qualified (`market.sp500`).
- Writes are idempotent (`CREATE OR REPLACE TABLE … AS SELECT`), and artifacts go to
  `HERMETIC_OUT` under fixed names.
- Dependencies are declared in the notebook's PEP 723 header, so the sandbox can rebuild them.

Both the brief (`.hermetic/CLAUDE.md.template`) and the conventions are yours to edit.

## Design choices

- **Use existing tools.** Claude Code worktrees and Remote Control, marimo's sandboxed
  notebooks, ClickHouse's query log, and git. hermetic is the glue, not a platform.
- **Trust the record, not the agent.** Provenance comes from git and the database, not from
  what the agent says it did.
- **Keep the human in charge.** hermetic never merges, never accepts results and never
  deletes data. You decide which runs count, and what carries over from one question to the
  next (through your `CLAUDE.md`).

## Status

hermetic is **alpha** (v0.9.3) and built for one researcher's daily work: a single machine,
ClickHouse as the data source, Claude Code as the agent. It is not yet:

- cleaning up `scratch_*` and `run_*` databases,
- verifying runs after the fact,
- managing ClickHouse users and permissions for agents,
- integrating with GitHub pull requests or CI.

Ideas and issues are welcome.

## Documentation

- [`docs/SPEC.md`](docs/SPEC.md): the specification, the source of truth for behaviour.
- [`docs/DECISIONS.md`](docs/DECISIONS.md): decisions made while implementing it.
- [`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md): tests, the end-to-end suite and manual checks.

## Citing

If hermetic helps your research, please cite it; GitHub's "Cite this repository" button uses
[`CITATION.cff`](CITATION.cff).

## License

[MIT](LICENSE) © 2026 Ufuk Bombar

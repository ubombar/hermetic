# hermetic — v0 specification

hermetic.tools · status: ready to implement

This document is the complete brief for building hermetic v0. Build exactly what is
described here. Anything not described here is out of scope (see §10).

---

## 1. Overview

hermetic does two things:

1. **Workspaces.** Gives a piece of research work an ID, a folder with a `CLAUDE.md` and a
   marimo notebook, its own git worktree (which shows the agent only its own workspace), and a
   Claude Code session attached to it that can also be opened from claude.ai and the Claude
   apps (Remote Control).
2. **Traceable runs.** Turns a committed marimo notebook into an immutable run record: the
   rendered HTML report, the artifacts the notebook wrote, and a manifest (`run.json`) that
   records exactly what produced them (commit, SQL, ClickHouse tables, hashes).

hermetic does **not** know about accepted runs, answers, knowledge bases or question graphs.
Those are conventions of the user and live outside `.hermetic/`. hermetic never reads them.

### Workflow it supports

1. `hermetic new` creates a workspace from a question title and its content (stdin).
2. `hermetic agent` prepares the workspace's worktree and starts a Claude Code session in it.
3. The agent calls `hermetic nb start` and works live in the marimo notebook through
   `hermetic nb …` (scratch database, nothing official).
4. When done, the agent commits, calls `hermetic run`, commits the run, and calls
   `hermetic finish` to hand the work over. Only runs produce results that may be cited.
5. The human reviews the run and merges the branch, or resumes the agent with more to do
   (steps 3–4 again, as often as needed).

---

## 2. Repository layout

hermetic is used inside an existing git repository (the "research repo").

```
<repo>/
├── .gitignore                       # hermetic init adds:  .claude/worktrees/, __marimo__/, notebook locks
├── .hermetic.yml                    # TRACKED: the hermetic version the repo was set up with
├── .hermetic/                       # TRACKED in git
│   ├── CLAUDE.md.template           # created by `hermetic init`, user may edit it
│   ├── workspaces/
│   │   └── Q0001/
│   │       ├── CLAUDE.md            # rendered from the template, title + stdin
│   │       ├── notebook.py          # marimo notebook (generated with the connection helper)
│   │       └── notebook.lock        # IGNORED: only while its kernel runs (§3.4)
│   └── runs/
│       └── Q0001/
│           └── r7f3a2/               # one folder per run, read-only once written
│               ├── report.html      # marimo HTML export
│               ├── run.json         # manifest (§5)
│               ├── export.log       # stdout/stderr of the export
│               └── artifacts/       # anything the notebook wrote: csv, png, parquet, md, …
├── .claude/skills/hermetic-coordinator/SKILL.md  # TRACKED: created by `hermetic init` if missing (§3.1)
└── .claude/worktrees/               # IGNORED: Claude Code's worktrees, one per workspace
    └── q0001/                       # sparse checkout on branch worktree-q0001 (§3.3)
        ├── …                        # the whole repository except .hermetic/, plus:
        ├── .hermetic/workspaces/Q0001/
        ├── .hermetic/runs/Q0001/    # once the agent has run
        └── workspace -> .hermetic/workspaces/Q0001   # untracked link
```

- `.hermetic/` is fully tracked. Worktrees only contain committed files, so the workspace must
  be committed before a worktree is created.
- `.claude/worktrees/` must be ignored, otherwise `git status` is never clean in the main
  checkout and `hermetic run` would always refuse.
- `__marimo__/` (marimo's cache) must be ignored for the same reason.
- `.hermetic.yml` (added 2026-12-05 at the researcher's request) records the hermetic version
  that set the repository up: `hermetic_version: "0.8.1"`. hermetic writes it but does not read
  it yet; it is not a configuration file.

### IDs

- Workspace ID: `Q` + 4 digits, `Q0001`, `Q0002`, … Next ID = highest existing folder in
  `.hermetic/workspaces/` + 1. Lowercase form (`q0001`) is used for worktree, session and
  database names.
- Run ID: `r` + 5 random lowercase hex characters, e.g. `r7f3a2` (`"r" + secrets.token_hex(3)[:5]`).
  Regenerate on collision with an existing run folder.
- Run reference: `Q0001/r7f3a2`.

---

## 3. Commands

All commands operate on the git repository containing the current directory
(`git rev-parse --show-toplevel`). All commands print a short human-readable result and exit
non-zero on failure, with a one-line error saying what to do.

### 3.1 `hermetic init`

Initialises the research repo.

1. If not inside a git repository, run `git init` in the current directory (changed
   2026-12-05 at the researcher's request; it used to fail).
2. If `.hermetic/` already exists: when `.hermetic.yml` is missing (a repository set up
   before it existed), write only `.hermetic.yml` and say to commit it; otherwise fail
   ("already initialised").
3. Create `.hermetic/`, `.hermetic/workspaces/`, `.hermetic/runs/` (with `.gitkeep` files).
4. Write the default `.hermetic/CLAUDE.md.template` (§6.1) and `.hermetic.yml` (§2), and,
   unless the file already exists, the coordinator skill
   `.claude/skills/hermetic-coordinator/SKILL.md` (added 2026-12-05 at the researcher's
   request; copied from `src/hermetic/templates/coordinator-skill.md`, not rendered). It is a
   Claude Code skill only the researcher invokes (`/hermetic-coordinator`): writing briefs,
   `hermetic new`, starting agents, reviewing runs, recording accepted findings.
5. Append `.claude/worktrees/`, `__marimo__/` and `.hermetic/workspaces/*/notebook.lock` to
   `.gitignore` if not already present.
6. Do not commit. Print `Initialised hermetic in <repo>.` (preceded by `Created a git
   repository.` after step 1's `git init`), then the next steps: describe the project in the
   root `CLAUDE.md`, commit, `hermetic new`, `hermetic agent`, review and merge or resume.

### 3.2 `hermetic new TITLE [--parent Q0003]... < stdin`

Creates a workspace (changed 2026-12-05 at the researcher's request: the title is a required
argument, the content is required).

- `TITLE` (required) is the question title: one non-empty line.
- `--parent` may be given multiple times.
- The question content comes from stdin, typically a heredoc:
```bash
hermetic new "How often do paths change per pair?" --parent Q0003 --parent Q0007 <<EOF
We saw unusual instability in Q0003 for pairs crossing AS3215...
EOF
```
- If stdin is a TTY (nothing piped) or the content is only whitespace, fail ("the question
  content is empty").

Steps:
0. Fail if the title or content is invalid (above).
1. Fail if not initialised.
2. Fail if `git status --porcelain` is not empty ("commit or stash your changes first").
3. Fail if run from inside a `.claude/worktrees/` checkout (IDs must be assigned on main).
4. Fail if any `--parent` does not exist in `.hermetic/workspaces/`.
5. Assign the next ID.
6. Create `.hermetic/workspaces/<ID>/`:
   - `CLAUDE.md`: render `.hermetic/CLAUDE.md.template` by replacing `{{QUESTION_ID}}`,
     `{{QUESTION_TITLE}}` (the title, trimmed), `{{QUESTION_CONTENT}}` (stdin text without
     leading and trailing blank lines), `{{QUESTION_ID_LOWER}}` (e.g. `q0001`) and
     `{{PARENTS}}`: without parents, nothing; otherwise the sentence "This question is
     derived from the work on Q0003 and Q0007." followed by a blank line. Parents are a label:
     the agent cannot see their files (§3.3); what it needs from them the researcher puts in
     the root `CLAUDE.md`.
   - `notebook.py`: the default notebook (§6.2) with `{{QUESTION_ID}}` replaced.
7. `git add` the workspace folder and commit with message `hermetic: new workspace <ID>`.
8. Print the ID.

### 3.3 `hermetic agent <ID> [--resume] [--name <name>]`

Starts or resumes the Claude Code research session for a workspace. Runs in the foreground
until the session ends (the user typically runs it inside `tmux`).

Run from the main checkout's repo root.

Without `--resume`:
1. Fail if `.hermetic/workspaces/<ID>/` does not exist in the current commit.
2. Fail if `.claude/worktrees/<id>/` already exists: "worktree for <ID> already exists, use
   --resume".
3. Fail if `workspace` exists in the current commit (the repository's own folder would be
   hidden by the link) or if branch `worktree-<id>` already exists.
4. Prepare the worktree (added 2026-12-05 at the researcher's request), so the agent sees the
   repository without `.hermetic/`, except its own workspace and runs:
   - `git worktree add --no-checkout -b worktree-<id> .claude/worktrees/<id>`;
   - in it, `git sparse-checkout set --no-cone '/*' '!/.hermetic/' '/.hermetic/workspaces/<ID>/'
     '/.hermetic/runs/<ID>/'`, then `git checkout`;
   - the link `workspace -> .hermetic/workspaces/<ID>` at the worktree root, and `/workspace`
     in the shared `info/exclude` of the repository, so the link is never committed.
   If a step fails, the worktree and branch are removed again.
5. With `HERMETIC_QUESTION=<ID>` added to the environment, exec:
```bash
claude <permissions> -w <id> -n <session name> --rc -- "Read workspace/CLAUDE.md first, then begin."
```

With `--resume`:
1. Fail if `.claude/worktrees/<id>/` does not exist ("no worktree for <ID>, run without --resume").
2. Restore the `workspace` link and the exclude line if missing.
3. With `HERMETIC_QUESTION=<ID>` in the environment, in directory `.claude/worktrees/<id>/`,
   exec:
```bash
claude <permissions> --continue --rc
```

`<permissions>` (added 2026-12-05 at the researcher's request, so the agent runs unattended): `--permission-mode auto --allowedTools Bash Edit Write NotebookEdit WebFetch WebSearch`.

Session name (`-n`, changed 2026-12-05 at the researcher's request; the worktree is still
`-w <id>`). It always starts with the ID:
- `--name <name>` gives `<ID> · <name>` (or `<name>` as given if it already starts with the ID);
- otherwise, best effort, the question title: the text after the first `# Question:` line in
  the workspace `CLAUDE.md`, `<ID> · <title>`, shortened to 60 characters;
- otherwise `<ID> · New Session`.

`--name` is an error with `--resume`, which keeps the session's name.

Notes (verified, see §7):
- The `--` is required: `--rc` takes an optional name and would otherwise swallow the message.
- `claude -w <id>` finds the worktree hermetic prepared at `.claude/worktrees/<id>` (branch
  `worktree-<id>`) and uses it; the session starts at the worktree root. The workspace
  `CLAUDE.md` is **not** loaded automatically, which is why the first message points to it.
- Never re-run `claude -w <id>` to resume: it reuses the worktree but starts a new
  conversation.

### 3.4 `hermetic nb …`: the live notebook

Added 2026-12-05 at the researcher's request (v0.9.0). Replaces `hermetic explore` and
`hermetic open`. Everything the agent does in its notebook goes through these commands; it
never calls marimo itself. Inside an agent's worktree the ID is left out (§3.9); elsewhere
`start`, `stop`, `open` and `check` take it as their argument (`hermetic nb start Q0001`) and
the other commands as `-q ID` (`hermetic nb list -q Q0001`). `stop`, `open` and the cell
commands find the kernel in whichever checkout holds its live lock, so the human can reach an
agent's notebook from the main checkout.

#### The kernel and its lock

- `nb start` does what `explore` did (query-log check, `scratch_<id>`, environment with
  `HERMETIC_RUN=explore`, `HERMETIC_DB=scratch_<id>`,
  `HERMETIC_OUT=<system temp dir>/hermetic/<ID>/nb`, `marimo edit --sandbox --headless` on a
  free port, one websocket attach, the notebook ID from `pair list --url <url>` with retries),
  **in a background process of its own** (own process group, output to
  `<system temp dir>/hermetic/<ID>/marimo.log`). It then runs every cell once, so the kernel
  matches the notebook, writes the lock, prints the URL, the notebook path, the number of
  cells and how many failed, and `Ready.`, and returns. With a live lock, it prints that
  kernel's details instead of starting a second one.
- The lock is `.hermetic/workspaces/<ID>/notebook.lock`, next to the notebook in the checkout
  that started it (main checkout or agent worktree), mode 0600, ignored by git (§3.1). JSON:
  `question`, `url` (with `access_token`), `notebook_id`, `pid` (the background hermetic
  process), `port`, `notebook`, `checkout`, `out`, `started_at`, `hermetic_version`, `format`
  (1). Fixed facts only; cells and their status are read live. A lock whose `pid` is gone is
  stale: ignored, and replaced by the next `nb start`.
- `nb stop` sends SIGTERM to the lock's `pid`; that process stops marimo's process group and
  removes the lock. Waits up to 30 s, then prints `Stopped. Notebook saved: <N> cells.`
- `nb open [--print]` opens the lock's URL in the browser (`--print` only prints it). Allowed
  for the agent: the brief tells it to open the notebook right after `nb start`.
- Every change goes through the server, which saves `notebook.py` at once; nothing else writes
  the file while the kernel runs.

#### Cells

| Command | Does |
|---|---|
| `nb list` | The cells in order: position, ID, status, kind (`python`, `sql`, `markdown`), first line of code, names defined. |
| `nb show ID` | One cell's code and its last result block, without running it. |
| `nb eval < python` | Runs the code in the kernel's scratchpad (it sees the notebook's variables), not as a cell; prints the value of its last expression and its stdout/stderr. Nothing is saved. |
| `nb append [--sql [--as NAME] \| --md] < code` | Creates a cell at the end, runs it, prints its result block. |
| `nb insert (--after ID \| --before ID) [--sql … \| --md] < code` | The same, at a position. |
| `nb replace ID [--sql … \| --md] < code` | Replaces the cell's code, reruns it, prints its result block. |
| `nb move ID (--after ID \| --before ID)` | Moves a cell. |
| `nb rm ID` | Deletes a cell. |
| `nb rerun ID` | Runs a cell again and prints its result block. |

- Code always comes on stdin. `--sql` wraps it as `NAME = mo.sql(f"""<sql>""", engine=client)`
  (`NAME` defaults to `_df`), so the query goes through the logged client; `--md` wraps it as
  `mo.md(r"""<text>""")`. Text containing `"""` is refused for both.
- Every cell is created and replaced with `hide_code=True`; there is no option to show code.
- Positions 1 and 2 (the connection cell and the title cell, §6.2) are fixed: they cannot be
  replaced, moved or removed, and no new or moved cell may end up at position 1 or 2 (it may
  become position 3). They can be rerun.
- A command that runs a cell makes two `pair execute` calls: the first changes and runs
  (marimo applies the change and waits for the run), the second reads the result, because a
  call only sees outputs from before it started (§7).
- `--timeout SECONDS` (default 600) on every command that runs a cell. On timeout, or when the
  command itself is stopped, the cell is interrupted (marimo interrupts the kernel when the
  `pair execute` client disconnects) and the block says `interrupted`.

#### The result block

```
cell FjMc · ok
── output ──
   a    b
   0    0
   …
… (5000 rows in total, 20 shown)
── stdout ──
hello
── also ran ──
XOeZ ok · TVaT error
```

- Status: `ok` (marimo's `idle` without errors), `error`, `interrupted`, `stale`, or marimo's
  other names.
- Output: tables as text (the first page marimo sends, 10 rows, at most 20, with the total), markdown and
  HTML as text, images saved under `<out>/cells/` with the path shown, anything else by MIME
  type and size. stdout and stderr per cell, `── error ──` with marimo's errors; long texts
  are cut at 4000 characters.
- `also ran`: the other cells marimo ran because of the change, with their status.
- Exit code: 0 if the cell is `ok`, 1 otherwise, 2 if hermetic itself failed (no kernel,
  marimo unreachable, bad arguments).

#### Before a run, and dependencies

- `nb check`: runs the **saved** notebook top to bottom the way `hermetic run` would
  (`marimo export html --sandbox`, `HERMETIC_RUN=check`, `HERMETIC_DB=scratch_<id>`, a temp
  `HERMETIC_OUT`), records nothing, and prints `ok` or the failing cells with their errors.
  Works with or without a running kernel.
- `nb dep add NAME…`: installs the packages in the kernel's sandbox and pins them in the
  notebook's PEP 723 header (marimo's `ctx.packages.add` does both), so `hermetic run` gets
  them. Needs a running kernel.

### 3.5 `hermetic run [<ID>] [--force]`

The official run. Never commits, never deletes databases. Inside an agent's worktree the ID
may be left out (§3.9).

1. Fail if `.hermetic/workspaces/<ID>/notebook.py` does not exist.
2. Check `git status --porcelain`. If not empty: fail ("commit first, or use --force"),
   unless `--force`, in which case record `forced: true` and the list of dirty paths.
3. Record `commit` = `git rev-parse HEAD` and `question_commit` =
   `git log -1 --format=%H -- .hermetic/workspaces/<ID>`.
3a. Fail unless `SYSTEM FLUSH LOGS` is allowed and `system.query_log` is readable, before
   anything is created (added 2026-12-05 after the first end-to-end test).
4. Generate the run ID; create `.hermetic/runs/<ID>/<run>/artifacts/`, and write `run.json`
   with `"status": "running"` at once, so a run killed half-way says so. hermetic's own
   progress and any traceback go to `run.log` in the run folder.
5. `CREATE DATABASE run_<id>_<run>` (e.g. `run_q0001_r7f3a2`).
6. Delete the `__marimo__/` cache directory next to the notebook, so nothing cached from
   exploring is reused.
7. With the environment (§4) set to `HERMETIC_RUN=<run>`, `HERMETIC_DB=run_<id>_<run>`,
   `HERMETIC_OUT=<absolute path of the run's artifacts/ folder>`, execute:
```bash
uvx marimo@0.26.1 export html --sandbox .hermetic/workspaces/<ID>/notebook.py \
    -o .hermetic/runs/<ID>/<run>/report.html
```
   Capture stdout and stderr to `export.log`. Exit code 0 → `status: "success"`, otherwise
   `status: "failed"` (marimo returns non-zero if any cell errors; the HTML may still exist).
8. `SYSTEM FLUSH LOGS`, then read `system.query_log` where
   `log_comment = '<ID>/<run>'` (all query types, including exceptions), from one minute
   before the start to one minute after the end.
9. Build `run.json` (§5):
   - `queries`: each query's text, type, start time, duration, read rows, exception if any.
   - `tables_read`: union of `tables` from the query log, excluding tables in the run database.
   - `tables_created`: tables in the run database (`system.tables`) with `count()` row counts.
   - `files`: sha256 of `report.html` and of every file under `artifacts/` (relative paths).
   - `summary`: the contents of `artifacts/summary.json` if it is a JSON object, else `null`.
   If any step from 5 on raises, the run is still recorded: `status: "failed"`,
   `failed_stage` (the step, e.g. `reading the query log`), `error` (one line), the fields
   gathered so far, and the traceback in `run.log`. A notebook that exits non-zero gives
   `failed_stage: "running the notebook"`.
10. Make the whole run folder read-only (`chmod -R a-w`), whatever the status.
11. Print the run reference, the commit, and the status. Exit non-zero if the run failed,
    naming the failed stage and error. Failed runs are kept, not deleted.

### 3.6 `hermetic ps [-a]`

Added 2026-12-05 at the researcher's request (v0.9.0). A table of questions, like
`docker ps`, for the human or a coordinator; refused inside an agent's worktree.

| Column | From |
|---|---|
| `ID` | `.hermetic/workspaces/` of the main checkout |
| `TITLE` | the `# Question:` line of its `CLAUDE.md`, cut to 40 characters |
| `STATE` | `new` (no worktree), `working` (worktree, not finished), `finished` (branch `worktree-<id>` ends with a `hermetic: finish <ID>` commit), `merged` (that branch is contained in `HEAD` of the main checkout) |
| `NOTEBOOK` | `running · <N> cells` from a live lock (main checkout or `.claude/worktrees/*`), else `-` |
| `LATEST RUN` | the run with the highest `started_at` (in the worktree if there is one) and its status |

Without `-a`, only questions with a worktree or a live notebook; `-a` lists all.

### 3.7 `hermetic finish [<ID>]`

Added 2026-12-05 at the researcher's request. The agent hands its work over to the human. It
is not the end of the workspace: the human may resume the agent, which then finishes again.

1. Fail unless run inside an agent's worktree (§3.9).
2. Fail if the workspace has a live `notebook.lock` in this checkout ("stop it with
   `hermetic nb stop`").
3. Fail if `git status --porcelain` is not empty ("commit them").
4. Take the latest run of the workspace (highest `started_at` in
   `.hermetic/runs/<ID>/*/run.json`). Fail if there is none, if it failed, if it was forced,
   or if `.hermetic/workspaces/<ID>/` differs between the run's `commit` and `HEAD`.
5. Commit (allowing an empty commit) with message `hermetic: finish <ID>` and body
   `Run: <ID>/<run>`.
6. Print the run reference and commit, what the agent reports to the human, and the human's
   choices: `git merge worktree-<id>` or `hermetic agent <ID> --resume`.

hermetic never merges: the human does.

### 3.8 `hermetic help [<command>]`

Added 2026-12-05 at the researcher's request. Without an argument, the same as
`hermetic --help`: an overview of the workflow (init, new, agent, nb → run → finish,
review, merge or resume), the rule for agent worktrees, and the list of commands. With a
command, its help (the same as `hermetic <command> --help`).

### 3.9 Commands inside an agent's worktree

Added 2026-12-05 at the researcher's request. hermetic is inside an agent's worktree when,
in this order: `HERMETIC_QUESTION` is a workspace ID (set by `hermetic agent` for the whole
session), or the repository root has a `workspace` link to `.hermetic/workspaces/<ID>`, or the
repository root is `.claude/worktrees/<id>`. There:

- `nb …` (all of it), `run` and `finish` work for that workspace only, and the ID is left out
  (since v0.9.0; it was `explore`, `run`, `finish`);
- every other command (`init`, `new`, `agent`, `ps`, `doctor`), or an allowed one with another
  ID, fails with a message written for the agent: what is not available, that only
  `hermetic nb …`, `hermetic run` and `hermetic finish` work here, and to finish its work in
  `workspace/` and run `hermetic finish`.

This prevents mistakes, not a determined agent (it could leave the worktree or unset the
variable); the template's rules cover the rest.

### 3.10 `hermetic doctor`

Added 2026-12-05 after the first end-to-end test: checks, before an agent is started, what it
will need, and reports every result at once (`ok`, `FAIL`, or `skip` when an earlier check it
depends on failed); exits non-zero if any check fails. Not available inside an agent's
worktree.

1. `repository`: inside a git repository with `.hermetic/`.
2. `uv`: `uvx` on `PATH`. `marimo`: `uvx marimo@0.26.1 --version` reports 0.26.1 (fetches it
   the first time). `claude`: on `PATH`.
3. `clickhouse`: the `HERMETIC_CLICKHOUSE_*` settings connect and `SELECT 1` works.
4. `query log flush`: `SYSTEM FLUSH LOGS` is allowed. `query log read`: `system.query_log` is
   readable.
5. `database write`: `CREATE DATABASE IF NOT EXISTS hermetic_doctor`, create, write and read a
   `Memory` table `hermetic_doctor.probe`, then drop that table (the database is kept).

---

## 4. Notebook contract

### Environment variables

Names are fixed in v0 (configurable later).

| Variable | Set by | Meaning |
|---|---|---|
| `HERMETIC_CLICKHOUSE_HOST` | user's shell | default `localhost` |
| `HERMETIC_CLICKHOUSE_PORT` | user's shell | HTTP port, default `8123` |
| `HERMETIC_CLICKHOUSE_USER` | user's shell | required |
| `HERMETIC_CLICKHOUSE_PASSWORD` | user's shell | required (may be empty) |
| `HERMETIC_QUESTION` | `agent`, `nb`, `run` | workspace ID, e.g. `Q0001` |
| `HERMETIC_RUN` | `nb`, `run` | run ID, `explore` (live kernel) or `check` (`nb check`) |
| `HERMETIC_DB` | `nb`, `run` | `scratch_q0001` or `run_q0001_r7f3a2` |
| `HERMETIC_OUT` | `nb`, `run` | absolute path where the notebook writes artifacts |

hermetic itself also uses the four `HERMETIC_CLICKHOUSE_*` variables for its own ClickHouse
calls (create database, flush logs, read query log, count rows).

### Rules for notebooks

- Every ClickHouse query goes through the client from the generated helper cell (§6.2), or
  through `mo.sql(..., engine=client)`. That is what tags queries with
  `log_comment = "<QUESTION>/<RUN>"`; untagged queries are invisible to `run.json`.
- Unqualified table names land in `HERMETIC_DB`. Source tables are always referenced with
  their database (`retina.paths`).
- Tables created in `HERMETIC_DB` should use `CREATE OR REPLACE TABLE ... AS SELECT ...`, so
  reactive re-runs are idempotent.
- Artifacts are written only under `HERMETIC_OUT`, at fixed file names (no timestamps).
- Dependencies are declared in the PEP 723 header so `--sandbox` can build the environment.

---

## 5. `run.json`

```json
{
  "hermetic_version": "0.1.0",
  "marimo_version": "0.26.1",
  "question": "Q0001",
  "run": "r7f3a2",
  "ref": "Q0001/r7f3a2",
  "status": "success",
  "failed_stage": null,
  "error": null,
  "exit_code": 0,
  "started_at": "2026-12-05T09:12:03Z",
  "finished_at": "2026-12-05T09:41:57Z",
  "duration_s": 1794.2,
  "host": "research-vm-1",
  "commit": "a1b2c3d4e5f6...",
  "question_commit": "9f8e7d6c5b4a...",
  "forced": false,
  "dirty_paths": [],
  "clickhouse": {
    "host": "localhost",
    "port": 8123,
    "user": "ufuk",
    "database": "run_q0001_r7f3a2"
  },
  "tables_read": ["retina.paths"],
  "tables_created": [
    {"name": "run_q0001_r7f3a2.path_changes", "rows": 18234112}
  ],
  "queries": [
    {
      "query": "CREATE OR REPLACE TABLE path_changes AS SELECT ...",
      "type": "QueryFinish",
      "event_time": "2026-12-05T09:12:10Z",
      "duration_ms": 412345,
      "read_rows": 33012345678,
      "exception": null
    }
  ],
  "summary": {"pairs": 18234, "median_changes": 3},
  "files": {
    "report.html": "sha256:...",
    "artifacts/summary.json": "sha256:...",
    "artifacts/dist.png": "sha256:..."
  }
}
```

Timestamps are UTC ISO 8601. `files` keys are paths relative to the run folder. `status` is
`running` while the run is in progress (and stays so if it was killed), then `success` or
`failed`; for a failed run `failed_stage` and `error` say where and why. `summary` is the
notebook's `HERMETIC_OUT/summary.json` (one flat object of named numbers), or `null`.

---

## 6. Templates

### 6.1 Default `.hermetic/CLAUDE.md.template`

Written by `hermetic init`. The user may edit it; `hermetic new` uses whatever is there.
The default is `src/hermetic/templates/CLAUDE.md.template`.

### 6.2 Default `notebook.py`

Generated by `hermetic new`. `{{QUESTION_ID}}` is replaced. It must be a valid marimo notebook
for the pinned version (generate the boilerplate the way marimo does). The default is
`src/hermetic/templates/notebook.py.template`.

The header cell must keep working when `notebook.py` is opened with plain `marimo edit` (no
hermetic environment besides the ClickHouse credentials): it then behaves like explore mode.

---

## 7. Verified Claude Code behaviour

Tested with the current Claude Code release. Do not change these command lines.

| Purpose | Command | Result |
|---|---|---|
| Create worktree, start named session with Remote Control and a first message | `claude -w q0001 -n q0001 --rc -- "<msg>"` (from repo root) | Worktree `.claude/worktrees/q0001`, branch `worktree-q0001`, session starts at worktree root, message sent as first turn, env vars visible to the agent's shell, Remote Control on, visible on claude.ai |
| Same without `--` | `claude -n q0001 --rc "<msg>"` | Fails: `--rc` takes the message as the session name |
| Resume | `cd .claude/worktrees/q0001 && claude --continue --rc` | Same conversation, same Remote Control session, still named `q0001` |
| Re-run `-w` on existing worktree | `claude -w q0001 --rc` | Reuses worktree but starts a **new, unnamed** conversation — don't |
| `remoteControlAtStartup` via `--settings` | `claude --settings '{"remoteControlAtStartup": true}' ...` | Remote Control does not turn on — don't |
| Workspace `CLAUDE.md` auto-load | (session started at worktree root) | Not loaded — first message must point to it |
| `-w` on a worktree hermetic prepared (sparse, with link) | `claude -w q0001 -p "<msg>"` (2026-12-05, Claude Code 2.1.332, headless) | Uses that worktree, sparse view intact |
| Is `.claude/worktrees/` ignored by default? | `git check-ignore` | No — `hermetic init` must add it |

Verified marimo behaviour (0.26.1): `marimo export html` runs the notebook and exits non-zero
if any cell errors; a headless `marimo edit` server creates a notebook session only once a
client connects (one websocket attach is enough, and the session survives disconnect);
`marimo pair list` / `pair execute` work against that session.

Verified 2026-12-05 for `hermetic nb` (marimo 0.26.1; `tests/test_nb_live.py` checks the core):

| Behaviour | Result |
|---|---|
| `pair list` without `--url` | May not find the server: always pass `--url` |
| `pair list --url` right after the attach | Can be empty for a moment: retry |
| Code-mode mutations (`create_cell`, `edit_cell`, `run_cell`, …) | Applied when the `async with` block exits, which waits for the queued runs |
| A cell's `output` / `console_outputs` read in the call that ran it | `None` / empty: a snapshot from the call's start. Read them in a second call |
| A cell's stdout | Also echoed in the call's `stdout` |
| A cell that raises | The call reports `"outcome": "failed"` and exits 1, traceback in its `stderr`; the cell's status is `exception`, with structured `errors` |
| DataFrame output | `text/html` `<marimo-table>`: `data-data` (an HTML-escaped JSON string of a JSON list, first page) and `data-total-rows` |
| `mo.md` output | `text/markdown` holding HTML |
| The `pair execute` client is killed while a cell runs | The kernel is interrupted; the cell's status becomes `interrupted` |
| `ctx.packages.add("six")` on a sandboxed server | Installed, and pinned in the PEP 723 header (`"six==1.17.0"`) |
| `create_cell` | Saved at once as `@app.cell(hide_code=True)` (the default) |
| Cells of a freshly started server | Not run (the title cell is `stale`): `nb start` runs them once |

---

## 8. Implementation notes

- Python ≥ 3.11, a single package `hermetic`, CLI entry point `hermetic` (use `typer` or
  `click`). Installable with `uv tool install`.
- Dependencies: `clickhouse-connect`, `websockets` (for `ws_attach`), the CLI library.
  marimo is **not** a Python dependency of hermetic; it is always invoked as
  `uvx marimo@0.26.1` (single constant in the code).
- Git is used through the `git` CLI (subprocess), not a library.
- `hermetic agent` uses `os.execvpe` so Claude owns the terminal.
- Keep it small: one module per command plus `git.py`, `clickhouse.py`, `templates.py`.
- Templates are stored as package data.

---

## 9. Definition of done

Build a test script (`tests/e2e.sh` or pytest) that runs against a local ClickHouse
(`docker run clickhouse/clickhouse-server`) and a throwaway git repo, and passes:

1. `hermetic init` creates the layout and `.gitignore` lines; a second `init` fails.
   (Unit tests: in a folder without git, `init` runs `git init` first.)
2. With a dirty tree, `hermetic new` fails.
3. After committing, `hermetic new --parent ...` with an unknown parent fails;
   `echo "Count something." | hermetic new "Test question"` creates `Q0001`, commits it, and
   `CLAUDE.md` ends with `# Question: Test question` and the content.
4. `hermetic new Second` with no content fails; `echo c | hermetic new Second --parent Q0001`
   creates `Q0002`, whose `CLAUDE.md` says it is derived from the work on Q0001; a third
   workspace with two `--parent` flags names both.
5. Replace Q0001's notebook with a test notebook that creates a source table in a `src`
   database (setup step), runs `CREATE OR REPLACE TABLE t AS SELECT ... FROM src.x`, writes
   `summary.csv` and `plot.png` to `HERMETIC_OUT`; commit.
6. `hermetic run Q0001` succeeds: `report.html`, `export.log`, `artifacts/summary.csv`,
   `artifacts/plot.png`, `run.json` exist; `run.json` has the right commit and
   question_commit, `tables_read` includes `src.x`, `tables_created` lists `t` with the
   correct row count, `queries` is non-empty, every file hash matches; the folder is
   read-only; database `run_q0001_<run>` exists.
7. With an uncommitted change, `hermetic run Q0001` fails; with `--force` it runs and
   `run.json` has `forced: true` and the dirty path.
8. A notebook with a failing cell produces a run with `status: "failed"`, kept on disk, and a
   non-zero exit code.
9. Unit tests cover the agent's worktree (only its own workspace visible, the link,
   committing and merging), the refusals inside it (§3.9) and `hermetic finish`.
10. `hermetic agent` is tested manually (it needs Claude Code); document the manual check in
   `docs/DEVELOPMENT.md`.
11. `hermetic nb` (§3.4) is tested against a real headless marimo server when
   `HERMETIC_LIVE_MARIMO=1` (`tests/test_nb_live.py`): start, every cell command, the result
   block, timeouts, `stop`; `nb check` and `nb dep add` too. Unit tests cover the lock, the
   result block and `ps` without a server.

---

## 10. Out of scope for v0

- Dropping or cleaning up `run_*` / `scratch_*` databases.
- Verifying runs after the fact.
- Acceptance, answers, knowledge bases, question graphs (user conventions).
- GitHub, pull requests, CI runners, automation of any kind.
- Storing large artifacts outside git.
- Configurable variable names, config files.
- Multiple worktrees or agents per workspace.
- Converting worktrees created before v0.6.0 (full checkouts) to the sparse view.
- ClickHouse users, permissions and limits.

---

## 11. Decisions made while writing this spec (review before building)

These were not explicitly discussed; change them if they're wrong.

1. `hermetic init` does not commit; the user commits.
2. `hermetic new` refuses to run inside a `.claude/worktrees/` checkout, so IDs are always
   assigned on main.
3. `hermetic explore` writes artifacts to a temp directory outside the repo, so exploring never
   dirties the tree.
4. `hermetic run` deletes the notebook's `__marimo__/` cache folder before the run.
5. `export.log` (the export's stdout/stderr) is stored in the run folder.
6. `run.json` also records `hermetic_version`, `marimo_version`, `host`, `exit_code`,
   `duration_s` and the ClickHouse connection (without the password).
7. marimo is pinned to 0.26.1, the version the headless-attach experiment was verified on.

Decisions made while implementing are recorded in `docs/DECISIONS.md`.

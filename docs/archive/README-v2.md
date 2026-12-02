# Hermetic

This document describes Hermetic for the coding agents that will implement it. It explains why Hermetic exists, how it works, which design decisions were made and why, and the exact interface to implement. Everything is described in prose and tables; when a detail is not specified here, it is deferred to `docs/DESIGN.md`.

## 1. Context

Hermetic is built for one researcher who studies network measurements and wants to test hypotheses quickly with the help of autonomous AI agents.

| Aspect | Situation |
|---|---|
| Machine | A single macOS machine running Docker Desktop. Everything runs locally; there is no cloud deployment. |
| Data | A ClickHouse server on a separate VM. It holds several databases; the largest measurement table has about 33 billion rows. Input tables are immutable: new measurements always go into new tables. |
| Other material | Reports and documentation written by the researcher in Markdown. |
| Typical outputs | JSON, Parquet, CSV and PNG files, Markdown reports, and new ClickHouse tables. |
| Agent | Claude Code, running autonomously, steered by the researcher through its own interface (attached terminal or Remote Control). |

The researcher wants agents to explore data, write analysis scripts and produce results with little supervision, while still being able to trust and trace every result that is kept.

## 2. Problem

Conventional agent environments give no guarantees about where a result came from:

- **Reproducibility.** A figure may have been produced by a script that was later changed or deleted, with dependencies that were never recorded.
- **Execution provenance.** There is no record proving that a result was produced by a particular piece of code, from particular inputs, at all.
- **Integrity.** An agent with write access can modify existing results or the data they were computed from.
- **Isolation.** Concurrent research tasks can interfere with each other's files and tables.

As a result, agent-produced research cannot be trusted or independently verified.

## 3. Proposed solution

Hermetic is a small command-line tool that provisions an isolated environment for each research task and controls how results get published.

The core idea is to separate **working** from **publishing**:

- **Working** is free and untrusted. Inside its container the agent may explore data, write code, run anything and iterate as often as it likes. Nothing it produces there counts as a result.
- **Publishing** is controlled. A result exists only if the agent submits a git commit, the human has Hermetic execute that commit in a fresh container with only the inputs it declared, Hermetic records the provenance, and the human accepts the outcome. Published results are immutable and readable by every task.

The **research task** is the unit of work. Containers and agent sessions are disposable resources attached to a task; the task's workspace, submissions and published results are persistent and survive any container being stopped or deleted.

Hermetic relies on existing tools rather than custom infrastructure: Docker for isolation and the system environment, uv for Python, git for code identity, tmux for the agent session, ClickHouse users and grants for table access, and plain files for communication.

### Non-goals

| Non-goal | Meaning |
|---|---|
| Production platform | One user, one machine, local Docker. |
| Agent harness or workflow engine | Hermetic provisions and manages environments; Claude Code does the research. |
| Servers or daemons | Nothing runs on the host between commands. Nothing happens until the human runs a command. |
| Messaging system | The agent submits by writing a file; the human answers through the agent's Claude Code session. |
| Network sandboxing | Containers use Docker's default networking. |
| Concurrency coordination | Tasks may run at the same time; the human decides when. |
| Package caching | Every run installs its dependencies from scratch. |

## 4. How it works

### 4.1 Concepts

| Concept | Definition |
|---|---|
| Task | One research question. Owns a workspace, Claude Code state, its submissions, and a ClickHouse user and scratch database. Exists until removed with `hermetic task rm`. |
| Workspace | The task's working directory, a git repository fully writable by the agent. |
| Agent container | A disposable container in which Claude Code runs inside tmux. Removing it loses nothing. |
| Submission | A git commit the agent asks Hermetic to execute. Delivered as a git bundle file named after the commit's full hash. |
| Run (attempt) | One execution of a submission by Hermetic, in a fresh one-shot run container. A failed submission can be run again; each execution is a new attempt numbered 1, 2, … |
| Published run | An accepted run, published as `<name>@<n>` where `<n>` is a version number. Immutable and readable by every task. Its outputs are files and/or ClickHouse tables. |
| Provenance | The record of how a run was produced (section 4.8). |
| Research context | Instructions, objectives and data descriptions for the agent, stored in the task's `CLAUDE.md`. |

**Naming rules.** Task names, run names and table names consist of lowercase letters, digits and `_`. A `-` in a task or run name is mapped to `_` wherever an identifier is needed (task `rtt-study` uses database `task_rtt_study`). Hermetic validates every name and every output path before using it in a file path or SQL statement.

### 4.2 The agent's workflow

1. On startup, the agent reads its research context in `~/.claude/CLAUDE.md`, checks `/hermetic/results/` for outcomes of earlier submissions, and reads relevant material in `/hermetic/docs/` and `/hermetic/runs/`.
2. It explores ClickHouse with its task user: it can read the input databases and published runs, and write freely to its scratch database.
3. It writes code in `/workspace`, runs it as often as it likes (for example `uv run main.py`, with outputs going to `/workspace/out`) and commits to git.
4. When a result is ready, it makes sure `main.py` and `manifest.yml` are at the workspace root, commits, and runs `hermetic-agent test`. This checks the commit and runs it the way the host would, reporting missing or undeclared outputs. It repeats until the test passes.
5. It runs `hermetic-agent submit`, which writes the submission and returns immediately. It then tells the researcher that a submission is ready (through the Claude Code session) and continues working or waits.
6. When a one-line message arrives in its session pointing to `/hermetic/results/…`, it reads the outcome there: failure logs, a rejection reason, or the name of the published run. It acts on it, typically by fixing the code and submitting a new commit.

### 4.3 The human's workflow

1. Once per project: `hermetic init`, then fill in `.hermetic.yml` and `.hermetic.secrets.env`, and put reports into `.hermetic/docs/`.
2. Per research question: `hermetic task create <task>`, edit the task's `CLAUDE.md`, then `hermetic container up <task>` to start the agent and attach to it. Steering happens in that session or through Claude Code Remote Control.
3. When the agent reports a submission: `hermetic sub ps` to see it, `hermetic sub run <sha>` to execute it. If the run fails, the agent is notified automatically.
4. Review a successful run with `hermetic sub inspect <sha>` and `hermetic sub logs <sha>`, then `hermetic sub accept <sha>` or `hermetic sub reject <sha> --reason <text>`. The agent is notified either way.
5. `hermetic container down <task>` when done for the day; `hermetic container up <task>` resumes the same session later. `hermetic task rm <task>` when the question is closed; published runs remain.

### 4.4 Communication between agent and host

There are exactly two channels.

| Direction | Mechanism | Details |
|---|---|---|
| Agent to host | Submission file | `hermetic-agent submit` writes a git bundle of `HEAD` to `/hermetic/submissions/<full-sha>`. The host picks it up the next time any `hermetic` command runs. |
| Host to agent | Results mount and session pointer | Every outcome is written to the task's records, which the agent reads at `/hermetic/results/`. `hermetic sub run`, `sub accept` and `sub reject` also type one line into the agent's Claude Code session with `tmux send-keys`, for example `Run a1b2c3d failed; see /hermetic/results/<full-sha>/1/`. |

Rules for the session pointer:

- It is sent only if Claude Code is the process running in the tmux pane.
- It is a single literal line, followed by Enter sent separately.
- If the session is not running, nothing is lost; the agent finds the outcome in `/hermetic/results/` at its next startup.
- `--quiet` on the host command suppresses it.

### 4.5 Submission lifecycle

| State | Meaning | Allowed host commands | Next states |
|---|---|---|---|
| submitted | The bundle exists in the task's drop directory but the host has not seen it yet. | Any command (triggers ingest) | pending |
| pending | Ingested: the bundle is copied into the records and the commit is in the host mirror. | `sub run`, `sub reject` | running, rejected |
| running | An attempt is executing in a run container. | `sub logs -f`, `task rm --force` | succeeded, failed |
| failed | The latest attempt failed. Its logs are kept; its ClickHouse database is dropped. The agent is notified. | `sub run` (new attempt), `sub reject` | running, rejected |
| succeeded | The latest attempt succeeded and awaits review. | `sub accept`, `sub reject` | accepted, rejected |
| accepted | Final. Outputs are published as `<name>@<n>`. | none | none |
| rejected | Final. Outputs and the attempt database are deleted; the record and the reason are kept. | none | none |

If `hermetic-agent submit` finds a problem, it prints the error and writes nothing, so no submission exists.

Starting a new attempt drops the previous attempt's ClickHouse database. Run containers are started detached; `sub run` waits for completion, but if the terminal is closed or the Mac sleeps, the run continues and the next `hermetic` command records its result.

### 4.6 The submission

A submission is the whole workspace at a commit. The following files must be at the workspace root:

| File | Purpose |
|---|---|
| `main.py` | Entry point. Hermetic executes it in the run container. |
| `manifest.yml` | Describes the submission: name, description, methodology, inputs, outputs. |
| `pyproject.toml` | Python dependencies. |
| `uv.lock` | Locked dependencies. Only registry and pinned git sources are allowed; local paths and editable sources are refused. |
| `.python-version` | Pins the Python interpreter. |

Any other files in the commit are available to `main.py` (for example modules it imports).

Example `manifest.yml`:

```yaml
name: rtt_by_country
description: Median RTT per country from the March campaign.
methodology: >
  Filters ping measurements to successful replies, aggregates per destination
  country, and reports median and IQR of RTT.
inputs:
  - run: measurement_docs@1
  - table: measurements.ping_2025
outputs:
  - file: rtt_by_country.parquet
  - file: rtt_by_country.png
  - table: rtt_by_country
```

| Field | Required | Meaning |
|---|---|---|
| `name` | yes | Name under which the run is published if accepted. Follows the naming rules. |
| `description` | yes | One or two sentences on what the submission produces. |
| `methodology` | yes | How the result is computed. |
| `inputs[].run` | no | A published run `<name>@<n>`. Its files are mounted at `/hermetic/runs/<name>@<n>` and its tables are readable. |
| `inputs[].table` | no | An input table `<database>.<table>`. Readable during the run. |
| `outputs[].file` | no | A file path relative to `$HERMETIC_OUT_DIR`, without `..` or a leading `/`. |
| `outputs[].table` | no | A table name created in `$HERMETIC_OUT_DB`. |

Only declared inputs are granted to a run. Only declared outputs are collected.

`main.py` never hardcodes locations. It reads them from environment variables whose values depend on where it runs (full list in section 6.4):

| Variable | Agent container | `hermetic-agent test` | Run container |
|---|---|---|---|
| `HERMETIC_OUT_DIR` | `/workspace/out` (git-ignored) | A temporary directory | `/hermetic/out` |
| `HERMETIC_OUT_DB` | `task_<task>` | `task_<task>_test`, emptied before each test | `sub_<task>_<sha8>_<k>` |
| `HERMETIC_SAMPLE` | unset | May be set to `1` to run on a sample | Never set |

### 4.7 ClickHouse access

Containers connect to the ClickHouse VM directly over the network. If ClickHouse is only reachable through a port forward on the Mac, containers use `host.docker.internal`. The connection is configured in `.hermetic.yml`; the admin credentials are in `.hermetic.secrets.env`.

Hermetic uses the admin user to create and drop databases and users. The admin credentials never enter any container.

Inside every container, the connection is provided through `HERMETIC_CH_HOST`, `HERMETIC_CH_PORT`, `HERMETIC_CH_USER` and `HERMETIC_CH_PASSWORD`. In the agent container and during `hermetic-agent test` these are the task user's credentials; in a run container they are the run user's credentials. The image includes `clickhouse-client` configured from these variables. The workspace template's `pyproject.toml` includes `clickhouse-connect`, and its `main.py` starts with a connection built from the variables. Input databases and their meaning are described in the research context; the agent discovers schemas itself with `SHOW TABLES` and `DESCRIBE`.

Databases, users and grants are listed in section 6.5.

**Publishing tables.** Only plain `MergeTree` tables without TTL and without `ALIAS` columns can be published. Other engines, views and dictionaries are refused, because their contents can change after acceptance. When a run ends, Hermetic records each output table's row count and checksum. `sub accept` checks them again, creates `run_<name>_<n>`, moves the tables into it with `RENAME TABLE` (no data copy), and grants `SELECT` on it to every task user.

### 4.8 Trust, integrity and provenance

The agent, and all code it writes, including the code executed in run containers, is treated as untrusted. The agent never receives the Docker socket or ClickHouse admin credentials.

| Area | Protection |
|---|---|
| Submissions | A full commit hash identifies content exactly and git verifies it, so a submitted hash cannot mean different code. Every `hermetic` command first ingests new files from the drop directories: only regular files named with exactly 40 hex characters are accepted (no symlinks); the bundle is copied into the task's records with the time it was first seen; it is fetched into a host-only mirror repository with object checking enabled; the commit's presence is verified. After ingest, the agent deleting the file or rewriting its history has no effect. |
| Agent's repository | The host never runs git inside the workspace, whose configuration and hooks the agent controls. It only reads bundles. |
| Files | Published runs are mounted read-only and made read-only on the host. Only declared outputs are collected; symlinks and special files are refused; nothing is copied by following links. |
| ClickHouse | Each run attempt has its own user with access only to its declared inputs and its own database. The user is dropped when the run ends; output tables are checksummed at that moment and checked again at accept. Only immutable table types are published. |
| Python packages | No package cache is shared between containers. Each run installs its locked dependencies (not the project itself) into its own fresh environment outside the read-only workspace. |

**Provenance.** Every attempt's record contains:

| Group | Recorded items |
|---|---|
| Code | Full commit hash, archived code, tree listing. |
| Environment | Docker image ID and platform, Python and uv versions, run limits. |
| Inputs | Declared published runs with their content hashes; declared tables with their row counts; ClickHouse server version. |
| Execution | Start and end time, exit code, logs. |
| Outputs | File hashes; table row counts, checksums and engines. |

Results are not guaranteed to be byte-identical across re-runs: files may embed timestamps, and queries without ordering or with approximate functions can legitimately vary.

**Known gaps.**

| Gap | Consequence | Mitigation |
|---|---|---|
| The agent knows its task user's password. | It could embed the password in `main.py`, letting a run read the agent's scratch tables outside its declared inputs. | `sub run` refuses code that contains the task password. Fully closing this would need network restrictions, which are out of scope. |
| Containers have network access. | A run could fetch undeclared data from the internet. | None. Provenance records what was granted, not everything that was read. |

## 5. Design decisions

| Decision | Rationale | Rejected alternatives |
|---|---|---|
| Publishing requires an explicit submission executed by Hermetic. | A record produced by the agent about itself proves nothing; only an execution the agent does not control can be trusted. | Wrapping `uv run` to record every execution: the agent can always run code another way. |
| The agent never creates published results; the host does. | Keeps the trust boundary at the host. | Letting the agent publish files directly into a shared directory. |
| No servers or daemons; the human triggers runs. | Minimal moving parts; the human reviews every result anyway. | An HTTP server on the host; a background "emissary" process that runs submissions automatically; a mailbox polled by a watcher. |
| A submission is a git bundle named after the full commit hash. | The hash is self-verifying, so the file needs no protection against modification or deletion; reading a bundle avoids running git inside a repository the agent controls. | A tarball made by the agent (not self-verifying); a file containing only the hash, with the host fetching from the agent's repository (exposes the host to the agent's git configuration and hooks); making files create-only (not enforceable on Docker Desktop bind mounts). |
| One host-only mirror repository holds all ingested commits. | Submissions survive the agent rewriting or deleting its history. | Archiving directly from the agent's workspace. |
| Host-to-agent feedback is a read-only results mount plus a one-line tmux pointer. | Uses Claude Code's own session; full details live in files, so a missed message loses nothing. | A messaging layer; multi-line messages typed into the session (fragile). |
| One submission per task at a time, with fixed `main.py` and `manifest.yml` at the workspace root. | Simplest possible convention; one task is one research question. | Multiple submission directories; a configurable command in the manifest. |
| A YAML manifest describes the submission. | Records metadata and declared inputs and outputs, including ClickHouse tables. | Nix flakes: cannot express ClickHouse inputs or research metadata, and add heavy tooling. |
| uv only for the environment, together with the Docker image. | `uv.lock` plus the image ID pin what matters for Python analysis code. | Nix for system tools (can be added later next to the manifest if needed). |
| No package cache. | A shared cache could be poisoned by the agent; isolating it added complexity. | Shared cache; split agent and run caches with a separate offline step. |
| Per-run ClickHouse users, dropped at the end of the run, with output checksums verified at accept. | Grants enforce declared inputs; dropping the user and checking checksums prevents changes between run and review. | One shared writer user; trusting tables without verification. |
| Only plain `MergeTree` tables are published. | Other engines, TTL, views and remote tables can change contents after acceptance. | Allowing the whole MergeTree family. |
| Run names are global with increasing versions (`name@1`, `name@2`). | Simple; a later task can supersede an earlier result. Provenance records which task published each version. | Names prefixed with the task; refusing names already used. |
| A failed submission can be run again as a new attempt. | Transient failures (ClickHouse, memory, network) should not force a new commit. | One run per submission. |
| `hermetic-agent` has only `test` and `submit`, both performing the same checks. | Fast feedback for the agent without extra commands. | Separate `verify`, `status`, `logs` and `wait` commands. |
| The research context lives in `~/.claude/CLAUDE.md`, not in the workspace. | It is never part of a submission. | A `CLAUDE.md` in the workspace. |
| Claude Code state is a per-task directory mounted at `~/.claude`. | Sessions survive container recreation; the researcher's own `~/.claude` is never exposed. | Mounting the researcher's own Claude directory. |
| Everything lives under `.hermetic/` in the project root, with `.hermetic.yml` at the root. | The whole setup can be copied and moved; the configuration stays visible. | Global state in the user's home directory. |
| Default Docker networking, no restrictions. | The agent needs the Anthropic API, package registries and ClickHouse; restrictions add complexity. | Network sandboxing. |
| The CLI uses Docker-style noun–verb commands. | Familiar and organized; the same verbs mean the same thing everywhere. | A flat list of top-level commands. |
| The researcher's documents are a read-only directory, not published runs. | Every published run comes from an executed commit. | An `import` command that publishes documents as runs. |

## 6. Interface

### 6.1 `hermetic` (host, used by the human)

Commands follow Docker's noun–verb style. `ps` lists active items and `-a` lists all; `inspect` shows details; `rm` deletes. Every command first ingests new submissions and records the results of finished run containers. Wherever `<sha>` appears, a unique prefix of the commit hash is accepted; if a prefix matches in several tasks, `<task>/<sha>` is required.

| Command | Purpose |
|---|---|
| `hermetic init` | Create `.hermetic.yml`, `.hermetic.secrets.env`, `.hermetic/Dockerfile`, the `.hermetic/` layout and `.gitignore` entries in the current directory. |
| `hermetic task create <task>` | Create the workspace (git repository with templates), the submissions drop directory, the Claude state directory with `CLAUDE.md`, the ClickHouse task user and databases, and the task's `secrets.env`. |
| `hermetic task rm <task> [--force]` | Remove the task's container, workspace, Claude state, unpublished records, ClickHouse user and databases. Published runs remain. Refused while an attempt is running unless `--force`, which stops it. |
| `hermetic task ps [-a]` | Tasks whose agent container is running, with their pending submissions. `-a` lists all tasks. |
| `hermetic container up <task> [-d]` | Start the agent container with Claude Code in tmux (Remote Control enabled), then attach. `-d` starts without attaching. |
| `hermetic container down <task>` | Stop and remove the agent container. All task state is kept. |
| `hermetic container restart <task>` | `down` followed by `up -d`. |
| `hermetic container pause <task>` | Freeze the container's processes in place. |
| `hermetic container unpause <task>` | Resume a paused container. |
| `hermetic container attach <task>` | Attach to the tmux session. |
| `hermetic container ps [-a]` | Running agent and run containers. `-a` includes stopped ones. |
| `hermetic sub ps [-a]` | Pending and running submissions. `-a` includes failed, succeeded, accepted and rejected. |
| `hermetic sub run <sha> [--quiet]` | Run a pending or failed submission as a new attempt. On failure, notify the agent. |
| `hermetic sub logs <sha> [-f]` | Logs of the latest attempt. `-f` follows a running attempt. |
| `hermetic sub inspect <sha>` | Submission record, attempts, outputs and provenance. |
| `hermetic sub accept <sha> [--as <name>] [--quiet]` | Publish a succeeded submission as `<name>@<n>`. The name comes from the manifest unless `--as` is given. Notify the agent. |
| `hermetic sub reject <sha> [--reason <text>] [--quiet]` | Reject a pending, failed or succeeded submission. Notify the agent with the reason. |
| `hermetic run ps` | List published runs. |
| `hermetic run inspect <name@n>` | Show a published run with its provenance. |

### 6.2 `hermetic-agent` (inside the agent container, used by the agent)

| Command | Purpose |
|---|---|
| `hermetic-agent test` | Perform the submission checks on `HEAD`, then run it the way the host would: in a temporary copy, with a fresh environment, a temporary `HERMETIC_OUT_DIR` and the `task_<task>_test` database. Report declared outputs that are missing and outputs that were produced but not declared. Best-effort: it cannot detect undeclared inputs. |
| `hermetic-agent submit` | Perform the submission checks on `HEAD`, then write a git bundle of it to `/hermetic/submissions/<full-sha>` and return immediately with a message that the researcher will run and review it. |

Submission checks performed by both commands:

- No uncommitted changes in the workspace.
- `main.py`, `manifest.yml`, `pyproject.toml`, `uv.lock` and `.python-version` exist at the root of the commit.
- `manifest.yml` is valid, including names and output paths.
- Declared input runs exist in `/hermetic/runs/` and declared input tables exist in ClickHouse.
- `uv.lock` contains no local or editable sources.

The host repeats these checks at `sub run`; the agent-side checks are a convenience, not a guarantee.

### 6.3 Volumes

**Agent container.** Runs as a non-root user; the working directory is `/workspace`.

| Host path | Container path | Mode | Purpose and use |
|---|---|---|---|
| `.hermetic/tasks/<task>/workspace/` | `/workspace` | rw | The task's git repository. The agent writes code here, commits, and keeps `main.py` and `manifest.yml` at the root. `out/` is git-ignored and receives outputs of the agent's own runs. |
| `.hermetic/runs/` | `/hermetic/runs` | ro | All published runs, each with its outputs, code and provenance. The agent reads them to learn from past work and declares them as inputs. |
| `.hermetic/docs/` | `/hermetic/docs` | ro | The researcher's reports and documentation. Read-only reference material. |
| `.hermetic/records/<task>/` | `/hermetic/results` | ro | This task's submission records: state, attempts, logs, outputs, rejection reasons. The agent reads outcomes here. |
| `.hermetic/tasks/<task>/submissions/` | `/hermetic/submissions` | rw | Drop directory. Only `hermetic-agent submit` writes here. |
| `.hermetic/tasks/<task>/claude/` | `~/.claude` | rw | This task's Claude Code state and `CLAUDE.md` with the research context. Used as Claude Code's configuration directory. |

**Run container.** Runs as a non-root user; one container per attempt, removed after the result is recorded.

| Host path | Container path | Mode | Purpose and use |
|---|---|---|---|
| `.hermetic/records/<task>/<full-sha>/<k>/code/` | `/workspace` | ro | The submitted commit, archived from the host mirror. `main.py` is executed from here. |
| `.hermetic/runs/<name>@<n>/` (each declared input run) | `/hermetic/runs/<name>@<n>` | ro | Declared input runs only. |
| `.hermetic/records/<task>/<full-sha>/<k>/out/` | `/hermetic/out` | rw | Output files. Only declared outputs are collected. |

The Python environment of a run is created inside the run container, outside `/workspace`.

### 6.4 Environment variables

| Variable | Set in | Meaning |
|---|---|---|
| `HERMETIC_CH_HOST`, `HERMETIC_CH_PORT` | Agent, test, run | ClickHouse server. |
| `HERMETIC_CH_USER`, `HERMETIC_CH_PASSWORD` | Agent, test, run | Task user (agent, test) or run user (run). |
| `HERMETIC_OUT_DIR` | Agent, test, run | Directory for output files (values in section 4.6). |
| `HERMETIC_OUT_DB` | Agent, test, run | Database for output tables (values in section 4.6). |
| `HERMETIC_SAMPLE` | Test only, optional | `1` asks `main.py` to work on a sample. Never set in runs. |
| `HERMETIC_TASK` | Agent, test, run | The task name. |
| `CLAUDE_CODE_OAUTH_TOKEN` | Agent | Claude Code authentication, created once with `claude setup-token`. |

### 6.5 ClickHouse

Databases:

| Database | Purpose | Created by | Removed by |
|---|---|---|---|
| Input databases (for example `measurements`) | The researcher's data, listed in `.hermetic.yml`. Never written by Hermetic. | The researcher | The researcher |
| `task_<task>` | The agent's scratch space. | `task create` | `task rm` |
| `task_<task>_test` | Outputs of `hermetic-agent test`; emptied before each test. | `task create` | `task rm` |
| `sub_<task>_<sha8>_<k>` | Output tables of one attempt. | `sub run` | A new attempt, `sub reject`, or `sub accept` after its tables are moved |
| `run_<name>_<n>` | Tables of a published run. Read-only for everyone. | `sub accept` | Never |

Users:

| User | Used by | Rights | Lifetime |
|---|---|---|---|
| Admin (configured) | The `hermetic` host CLI only | Creates and drops databases and users, grants rights. | Managed by the researcher |
| `task_<task>` | Agent container, `hermetic-agent test` | `SELECT` on input databases and on every `run_*` database; all rights on `task_<task>` and `task_<task>_test`; query time and memory limits from `.hermetic.yml`. | `task create` to `task rm` |
| `sub_<task>_<sha8>_<k>` | One run attempt | `SELECT` on declared input tables and on the databases of declared input runs; all rights on its own `sub_…` database. | Created at `sub run`, dropped when the attempt ends |

`task create` grants the new task user `SELECT` on all existing `run_*` databases; `sub accept` grants every task user `SELECT` on the new one.

### 6.6 Files on disk

All paths are relative to the project root. Copying `.hermetic.yml`, `.hermetic.secrets.env` and `.hermetic/` moves the whole setup (ClickHouse tables excepted).

| Path | Written by | Purpose |
|---|---|---|
| `.hermetic.yml` | Researcher (template from `init`) | Configuration: Docker image, ClickHouse connection, input databases, agent query limits, run limits. No secrets. |
| `.hermetic.secrets.env` | Researcher (template from `init`) | ClickHouse admin credentials and the Claude Code token. Git-ignored. |
| `.hermetic/Dockerfile` | `init` | Base image: Claude Code, tmux, uv, git, `clickhouse-client`, `hermetic-agent`, non-root user. |
| `.hermetic/docs/` | Researcher | Reports and documentation. |
| `.hermetic/tasks/<task>/workspace/` | Agent | The task's git repository. |
| `.hermetic/tasks/<task>/claude/` | `task create`, then Claude Code | Claude Code state and `CLAUDE.md`. |
| `.hermetic/tasks/<task>/submissions/<full-sha>` | `hermetic-agent submit` | Submitted git bundles. |
| `.hermetic/tasks/<task>/secrets.env` | `task create` | The task user's ClickHouse password. Never mounted. |
| `.hermetic/mirror.git/` | Ingest | Host-only repository of all ingested commits. |
| `.hermetic/records/<task>/<full-sha>/bundle` | Ingest | Copy of the submitted bundle. |
| `.hermetic/records/<task>/<full-sha>/submission.yml` | Ingest, `sub run`, `sub accept`, `sub reject` | First-seen time, state, rejection reason. |
| `.hermetic/records/<task>/<full-sha>/<k>/record.yml` | `sub run` | Provenance of attempt `<k>`. |
| `.hermetic/records/<task>/<full-sha>/<k>/code/` | `sub run` | Archive of the commit taken from the mirror. |
| `.hermetic/records/<task>/<full-sha>/<k>/out/` | Run container | Output files. Deleted on reject. |
| `.hermetic/records/<task>/<full-sha>/<k>/logs/` | `sub run` | Run logs. |
| `.hermetic/runs/<name>@<n>/out/` | `sub accept` | Published output files. Read-only. |
| `.hermetic/runs/<name>@<n>/code/` | `sub accept` | Code that produced them. Read-only. |
| `.hermetic/runs/<name>@<n>/provenance.yml` | `sub accept` | Copy of the attempt's record. Read-only. |

### 6.7 Configuration

| Setting | File | Meaning |
|---|---|---|
| Docker image | `.hermetic.yml` | Image used for agent and run containers, built from `.hermetic/Dockerfile` by default. |
| ClickHouse host and port | `.hermetic.yml` | Address reachable from containers. |
| Input databases | `.hermetic.yml` | Databases the task users may read. |
| Agent query limits | `.hermetic.yml` | Maximum query time and memory for task users. |
| Run limits | `.hermetic.yml` | Optional timeout, CPUs and memory for run containers; Docker defaults when unset. |
| ClickHouse admin user and password | `.hermetic.secrets.env` | Used only by the host CLI. |
| Claude Code token | `.hermetic.secrets.env` | Passed to agent containers as `CLAUDE_CODE_OAUTH_TOKEN`. |

## 7. Later and status

**Later.** `hermetic run reproduce <name@n>` will re-run a published run and compare it with the original. A reproduction passes if the run succeeds, produces the same declared outputs, and table row counts match; differing file hashes are reported as warnings.

**Status.** Design phase. Next documents:

- `docs/REQUIREMENTS.md`: precise functional and non-functional requirements.
- `docs/DESIGN.md`: implementation design, including details deferred from this document (Claude Code startup and Remote Control, atomic accept, ClickHouse client configuration).

Assumptions to verify with small experiments before or during `docs/DESIGN.md`:

- Claude Code runs in a container with token authentication and a mounted configuration directory, and resumes sessions after the container is recreated.
- Remote Control works in that setup.
- `tmux send-keys` reliably delivers a line to Claude Code's interface.
- ClickHouse grants behave as described, and checksums on large output tables take acceptable time.

The previous version of this document is kept in `docs/archive/README-v1.md`.

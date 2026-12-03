# Hermetic

Hermetic is a small CLI that provisions isolated research environments for autonomous AI agents (Claude Code) and makes sure that every result they produce is traceable, reproducible and independently verifiable.

The agent works freely inside its environment: it explores data, writes scripts, tests hypotheses and iterates as often as it likes. None of that is trusted. Results are published only when the human runs the agent's submitted commit from outside, in a clean container, with the provenance recorded, and accepts the outcome.

## Why

Agents are good at fast exploratory research, but a conventional agent environment gives no guarantees about where a result came from. A figure in a report could come from a script that no longer exists, from data that was modified, or from a run that never happened. Hermetic separates *working* from *publishing*:

- The agent may do anything in its workspace.
- The agent can never create, modify or delete a published run.
- Every published run is produced by Hermetic from an exact git commit, with only the inputs it declared granted to it, and carries a record of how it was produced.

## Non-goals

- **Not a production platform.** It is built for a single researcher on a single machine with local Docker.
- **Not an agent harness or workflow engine.** It provisions and manages environments; Claude Code does the research.
- **No servers or daemons.** Nothing happens on the host until the human runs a command.
- **No messaging layer.** The agent submits by writing a file; the human answers through the agent's Claude Code session.
- **No network sandboxing.** Containers use Docker's default networking. Declared inputs are the only inputs Hermetic *grants*; it cannot prove that code read nothing else (see [Known gaps](#known-gaps)).
- **No concurrency coordination.** Tasks may run at the same time; the human decides when.
- **No package caching.** Every run installs its dependencies from scratch. Slower, but there is no shared state to protect.

Hermetic prefers existing tools over custom infrastructure: Docker for isolation and the system environment, uv for Python, git for code identity, tmux for the agent session, ClickHouse users and grants for table access.

## Core concepts

| Concept | Meaning |
|---|---|
| **Task** | The unit of work: one research question. Owns a workspace, Claude session state, its submissions and a ClickHouse user and database. Persistent until removed with `task rm`. |
| **Workspace** | The task's working directory, a git repository. Fully writable by the agent. |
| **Agent container** | Disposable environment where Claude Code runs in tmux. Can be stopped or deleted without losing anything. |
| **Submission** | A git commit the agent submits for execution, delivered as a git bundle named after its full hash. |
| **Run** | The human-triggered execution of a submission in a fresh, one-shot container. A failed submission may be run again (a new attempt), for example after a transient failure. |
| **Published run** | An accepted run, published as `<name>@<n>`. Immutable and readable by every task. Its outputs can be files and/or ClickHouse tables. |
| **Provenance** | The record of how a run was produced (see [Provenance](#provenance)). |

**Names.** Task names, run names and table names use lowercase letters, digits and `_` (a `-` in a task or run name is mapped to `_` where an identifier is needed, e.g. task `rtt-study` → database `task_rtt_study`). Hermetic validates every name and every output path before using it in a path or SQL statement.

## Communication

There are exactly two channels, both built from existing mechanisms:

| Direction | Channel |
|---|---|
| Agent → host | `hermetic-agent submit` writes a git bundle of `HEAD` to `/hermetic/submissions/<full-sha>`. |
| Host → agent | The outcome of every run is written to the task's records, which the agent can read at `/hermetic/results/`. `sub run`, `sub accept` and `sub reject` also type a one-line pointer into the agent's Claude Code session (`tmux send-keys`), e.g. `Run a1b2c3d failed; see /hermetic/results/<full-sha>/1/`. The human can also talk to the agent directly (attach or Remote Control). |

`submit` returns immediately, telling the agent that the human will run and review the submission.

The tmux pointer is sent only if Claude Code is the process in the pane, as a single literal line followed by a separate Enter. If the session is down, nothing is lost: the outcome is in `/hermetic/results/`, which the agent checks at startup.

## ClickHouse access

ClickHouse runs on a separate VM. Containers connect to it directly over the network; if it is only reachable through a port forward on the Mac, they use `host.docker.internal`. Connection details are configured once in `.hermetic.yml`, the admin credentials in the secrets file.

### Databases

| Database | Purpose | Created by |
|---|---|---|
| Input databases (e.g. `measurements`) | The researcher's data. Listed in `.hermetic.yml`. Never written by Hermetic. | The human |
| `task_<task>` | The agent's scratch space | `task create` |
| `task_<task>_test` | Outputs of `hermetic-agent test`, emptied on each test | `task create` |
| `sub_<task>_<sha8>_<k>` | Outputs of one run attempt | `sub run` |
| `run_<name>_<n>` | Tables of a published run | `sub accept` |

### Users and grants

Hermetic uses the admin user to create and drop databases and users. The admin credentials never enter a container.

| User | Used by | Rights | Lifetime |
|---|---|---|---|
| `task_<task>` | Agent container and `hermetic-agent test` | `SELECT` on input databases and on every `run_*` database; full rights on `task_<task>` and `task_<task>_test`; query time and memory limits from `.hermetic.yml` | `task create` → `task rm` |
| `sub_<task>_<sha8>_<k>` | One run attempt | `SELECT` on declared input tables and on the databases of declared input runs; full rights on its own `sub_…` database | Dropped as soon as the run ends |

When a run is accepted, `SELECT` on the new `run_<name>_<n>` is granted to every task user; `task create` grants `SELECT` on all existing `run_*` databases.

The task user's password is generated at `task create` and stored in `.hermetic/tasks/<task>/secrets.env`, which is never mounted. Per-run passwords exist only for the duration of the run.

### In the container

Hermetic passes the connection as environment variables, the same in the agent, test and run settings except for the user:

| Variable | Meaning |
|---|---|
| `HERMETIC_CH_HOST`, `HERMETIC_CH_PORT` | ClickHouse server |
| `HERMETIC_CH_USER`, `HERMETIC_CH_PASSWORD` | The task user (agent, test) or the run user (run) |
| `HERMETIC_OUT_DB` | Where output tables go (see [The submission](#the-submission)) |

The image includes `clickhouse-client`, configured from these variables, so the agent can explore interactively. The workspace template's `pyproject.toml` includes `clickhouse-connect`, and its `main.py` starts with a connection built from the variables. Input databases and their meaning are described in the research context (`CLAUDE.md`); the agent discovers schemas itself with `SHOW TABLES` and `DESCRIBE`.

### Publishing tables

Only plain `MergeTree` tables without TTL or `ALIAS` columns can be published; other engines, views and dictionaries are refused, because their contents can change after acceptance. When a run ends, Hermetic records each output table's row count and checksum. `sub accept` checks them again, then moves the tables into `run_<name>_<n>` with `RENAME TABLE` (no copy).

**Assumption:** input tables are immutable. New measurements go into new tables, so recording the table name and row count is enough to reproduce a run.

## Trust and integrity

The agent and everything it writes, including the code that runs in run containers, are treated as untrusted.

**Submissions.** A submission is a git bundle. A full commit hash identifies its content exactly and git verifies that the content matches, so the agent cannot make a submitted hash mean different code. Every host command first **ingests** new files: it accepts only regular files named with 40 hex characters (no symlinks), copies the bundle into the task's records with the time it was seen, fetches it into a host-only mirror repository with object checking enabled, and checks that the commit is present. The host never runs git inside the agent's workspace, whose configuration and hooks the agent controls. After ingest the agent can delete the file or rewrite its history without affecting the submission.

**Files.** Published runs are mounted read-only and made read-only on the host. A run's outputs are collected only if declared in the manifest, as relative paths without `..`; symlinks and special files are refused, and nothing is copied by following links.

**ClickHouse.** Each run has its own user, dropped when the run ends; output tables are checksummed at that moment and checked again at accept; only immutable table types are published (see [ClickHouse access](#clickhouse-access)).

**Python packages.** There is no package cache shared between containers. Each run installs its locked dependencies into its own fresh environment, so nothing one container does can affect another run's packages.

The agent never gets the Docker socket or ClickHouse admin credentials.

## Known gaps

- **The agent's own credentials.** The agent knows its task user's password and could embed it in `main.py`, letting a run read the agent's scratch tables outside its declared inputs. Closing this fully would need network restrictions, which are out of scope. As a deterrent, `sub run` refuses code that contains the task password.
- **The network.** Run code can reach the internet, so a run could fetch undeclared data. Provenance records what was granted, not everything that was read.

## Submission lifecycle

```
 hermetic-agent submit
        │
        ├── checks fail ──► error printed, nothing written
        ▼
    submitted (bundle in /hermetic/submissions)
        │  any host command: ingest
        ▼
     pending ──sub run──► running ──► failed ──sub run──► running (new attempt)
        │                    │           │
        │                    ▼           │
        │                succeeded ──sub accept──► accepted (published as <name>@<n>)
        │                    │           │
        └────────────────────┴───────────┴──sub reject──► rejected
```

- `sub run` is allowed on pending and failed submissions. Each run is a new attempt; starting one drops the previous attempt's database.
- `sub reject` is allowed on pending, failed and succeeded submissions, so the queue can be cleared without running anything.
- Accepted and rejected are final. A rejected submission loses its outputs but keeps its record and the reason. A failed attempt keeps its logs; its database is dropped.

1. **Test.** The agent runs `hermetic-agent test`. It first performs the submission checks: no uncommitted changes; `main.py`, `manifest.yml`, `uv.lock` and `.python-version` present; manifest valid, including names and output paths; declared inputs exist; `uv.lock` has no local or editable sources. It then runs the committed `HEAD` the way the host would, as a best-effort check: in a temporary copy with a fresh environment, a temporary output directory and the `task_<task>_test` database. Afterwards it reports declared outputs that are missing and outputs produced but not declared. It cannot catch undeclared inputs, since the agent container sees every table and published run; only the host run does.
2. **Submit.** `hermetic-agent submit` performs the same checks and writes the bundle.
3. **Run.** The human lists pending submissions and runs one. Hermetic checks again (the agent's checks are a convenience, not a guarantee), archives the commit from the mirror and executes it in a fresh container with only the declared inputs. The run container is started detached; `sub run` waits for it, but closing the terminal or the Mac sleeping does not lose the run, and any later host command picks up its result.
4. **Failure** is recorded and pointed out to the agent. The agent fixes the code and submits a new commit; if the failure was transient, the human runs the same submission again.
5. **Review.** The human inspects the outputs and logs of a successful run.
6. **Accept or reject.** An accepted run is published as `<name>@<n>`; the version increments for each accept under the same name. Either way the agent is told.

Because the agent hears nothing until the human acts, it is expected to run `hermetic-agent test` before submitting. A `main.py` may honour `HERMETIC_SAMPLE=1` to run on a sample during a test, since a full run over large tables can take hours; long tests run in the background. The host run never sets `HERMETIC_SAMPLE`.

## The submission

The workspace root holds the entry point and its manifest:

```
/workspace/
  main.py            # entry point
  manifest.yml       # what this submission is and what it needs
  pyproject.toml     # Python dependencies
  uv.lock            # required; registry or pinned git sources only
  .python-version    # required; pins the interpreter
  ...                # any other code main.py imports
```

```yaml
# manifest.yml
name: rtt_by_country
description: Median RTT per country from the March campaign.
methodology: >
  Filters ping measurements to successful replies, aggregates per destination
  country, and reports median and IQR of RTT.
inputs:
  - run: measurement_docs@1              # files at /hermetic/runs/measurement_docs@1, SELECT on its tables
  - table: measurements.ping_2025        # SELECT granted for this run
outputs:
  - file: rtt_by_country.parquet         # relative to $HERMETIC_OUT_DIR
  - file: rtt_by_country.png
  - table: rtt_by_country                # created in $HERMETIC_OUT_DB
```

`main.py` never hardcodes output locations. Hermetic sets:

| Variable | Agent container | `hermetic-agent test` | Run container |
|---|---|---|---|
| `HERMETIC_OUT_DIR` | `/workspace/out` (git-ignored) | temporary directory | `/hermetic/out` |
| `HERMETIC_OUT_DB` | `task_<task>` | `task_<task>_test` (emptied) | `sub_<task>_<sha8>_<k>` |

## Environment

The execution environment is defined by:

- **The Docker image**, configured in `.hermetic.yml` and shared by agent and run containers. It contains Claude Code, tmux, uv, git, `clickhouse-client` and `hermetic-agent`, and runs as a non-root user. `hermetic init` writes a base Dockerfile to start from. The image ID and platform are recorded in the provenance.
- **`.python-version`, `pyproject.toml` and `uv.lock`** in the submitted commit. A run installs the locked dependencies (not the project itself) into an environment outside the read-only workspace, then runs `main.py`.

Run containers can be given a timeout and CPU and memory limits in `.hermetic.yml`; when unset, Docker defaults apply.

**Claude Code in the container** authenticates with a long-lived token (`CLAUDE_CODE_OAUTH_TOKEN`, created once with `claude setup-token`). Its configuration directory is the task's mounted state directory, so onboarding and the session survive container recreation; the session resumes the previous conversation when there is one. The agent runs without permission prompts, which is acceptable because the container is the security boundary.

## Container view

**Agent container** (non-root, starting directory: `/workspace`)

| Path | Access | Contents |
|---|---|---|
| `/workspace` | rw | The task's git repository |
| `/hermetic/runs` | ro | All published runs, each with outputs, code and provenance |
| `/hermetic/docs` | ro | The human's reports and documentation |
| `/hermetic/results` | ro | This task's records: submissions, run state, logs, rejection reasons |
| `/hermetic/submissions` | rw | Drop location for this task's submission bundles |
| `~/.claude` | rw | This task's Claude Code state, including `CLAUDE.md` with the research context |

Published runs and docs are how the agent learns from past work; its own history is in git. The research context (instructions, objectives, data descriptions) lives in `~/.claude/CLAUDE.md`, not in the workspace, so it is never part of a submission.

**Run container**

| Path | Access | Contents |
|---|---|---|
| `/workspace` | ro | The submitted commit, archived from the mirror |
| `/hermetic/runs/<name>@<n>` | ro | Declared input runs only |
| `/hermetic/out` | rw | Outputs |

## Provenance

Every run record contains:

- the commit hash, the archived code and its tree listing;
- the image ID and platform, Python and uv versions;
- the declared inputs: published runs with their content hashes, tables with their row counts, and the ClickHouse server version;
- the run limits, start and end time, exit code and logs;
- for outputs: file hashes, and table row counts, checksums and engines.

Results are not guaranteed to be byte-identical across re-runs. Files may embed timestamps, and queries without ordering or with approximate functions can legitimately vary.

## CLI

### Host commands (human)

Commands follow Docker's noun–verb style. The same verbs mean the same thing everywhere: `ps` lists (only active items; `-a` for all), `inspect` shows details, `rm` deletes. Every command first ingests new submissions and picks up finished runs.

| Command | Purpose |
|---|---|
| `hermetic init` | Create `.hermetic.yml`, the secrets file, a base Dockerfile, the `.hermetic/` layout and `.gitignore` entries in the current directory |
| `hermetic task create <task>` | Create the workspace (git repo with templates), submissions drop directory, Claude state with `CLAUDE.md`, and ClickHouse user and databases |
| `hermetic task rm <task> [--force]` | Remove the task, its container, workspace, unpublished records and ClickHouse user and databases. Published runs remain. Refused while a run is in progress unless `--force`, which stops it. |
| `hermetic task ps [-a]` | Tasks with a running container, with their pending submissions; `-a` for all tasks |
| `hermetic container up <task> [-d]` | Start the agent container and the Claude Code session (tmux, Remote Control), then attach; `-d` to stay detached |
| `hermetic container down <task>` | Stop and remove the agent container; all state is kept |
| `hermetic container restart <task>` | `down` followed by `up -d` |
| `hermetic container pause\|unpause <task>` | Freeze and resume the container's processes in place |
| `hermetic container attach <task>` | Attach to the tmux session |
| `hermetic container ps [-a]` | Running agent and run containers; `-a` to include stopped ones |
| `hermetic sub ps [-a]` | Pending and running submissions; `-a` to include failed, accepted and rejected |
| `hermetic sub run <sha>` | Run a pending or failed submission (a new attempt) |
| `hermetic sub logs <sha> [-f]` | Logs of the latest attempt; `-f` to follow a running one |
| `hermetic sub inspect <sha>` | Record, outputs and provenance of a submission |
| `hermetic sub accept <sha> [--as <name>]` | Publish a succeeded submission as `<name>@<n>` (name from the manifest unless `--as`) |
| `hermetic sub reject <sha> [--reason <text>]` | Reject a pending, failed or succeeded submission |
| `hermetic run ps` | Published runs |
| `hermetic run inspect <name@n>` | A published run with its provenance |

Short hashes work wherever `<sha>` appears; if the same prefix matches in several tasks, use `<task>/<sha>`. `sub run`, `sub accept` and `sub reject` send the agent a one-line pointer; `--quiet` suppresses it.

### Agent commands (inside the container)

| Command | Purpose |
|---|---|
| `hermetic-agent test` | Check that `HEAD` is submittable, then run it the way the host would and report missing or undeclared outputs |
| `hermetic-agent submit` | Same checks, then write a bundle of `HEAD` to `/hermetic/submissions/<full-sha>` and return immediately |

## Typical workflow

```sh
hermetic init                        # once; edit .hermetic.yml and .hermetic.secrets.env
cp ~/notes/measurements.md .hermetic/docs/
hermetic task create rtt-study       # edit the research context if needed
hermetic container up rtt-study      # starts Claude and attaches; or steer via Remote Control

# inside: agent explores, commits, `hermetic-agent test`, `hermetic-agent submit`

hermetic sub ps                      # a1b2c3d rtt-study rtt_by_country pending
hermetic sub run a1b2c3d             # agent gets a pointer if it fails
hermetic sub inspect a1b2c3d         # inspect outputs, logs, provenance
hermetic sub accept a1b2c3d          # -> rtt_by_country@1, agent is told
# or: hermetic sub reject a1b2c3d --reason "include timeouts as a separate category"

hermetic container down rtt-study    # resume later with container up
```

## Layout on disk

Everything lives under the project root, so copying `.hermetic.yml`, `.hermetic.secrets.env` and `.hermetic/` moves the whole setup (ClickHouse tables excepted).

```
<root>/
  .hermetic.yml                       # configuration (no secrets)
  .hermetic.secrets.env               # ClickHouse admin credentials, Claude token (git-ignored)
  .hermetic/
    Dockerfile                        # base image, written by init
    docs/                             # human reports and docs     -> /hermetic/docs
    tasks/<task>/
      workspace/                      # git repo, agent-controlled  -> /workspace
      claude/                         # Claude state                -> ~/.claude
      submissions/                    # drop directory              -> /hermetic/submissions
        <full-sha>                    # git bundle written by the agent
      secrets.env                     # task user's ClickHouse password (never mounted)
    mirror.git/                       # host-only repository of all ingested commits
    records/<task>/                   # read-only for the agent     -> /hermetic/results
      <full-sha>/
        bundle                        # copy of the submitted bundle
        submission.yml                # first seen, state, reject reason
        <k>/                          # one directory per run attempt
          record.yml                  # provenance
          code/                       # archive of the commit
          out/                        # outputs (deleted on reject)
          logs/
    runs/<name>@<n>/                  # published, read-only        -> /hermetic/runs
      out/                            # files produced
      code/                           # the code that produced them
      provenance.yml                  # copy of the run record
```

## Later

- **`hermetic run reproduce <name@n>`**: re-run a published run and compare it with the original. It passes if the run succeeds, produces the same declared outputs and table row counts match; differing file hashes are reported as warnings.

## Status

Design phase. Next documents:

- `docs/REQUIREMENTS.md`: precise functional and non-functional requirements.
- `docs/DESIGN.md`: implementation design, including the details deferred from the README (Claude Code startup and Remote Control, atomic accept, how the ClickHouse client is configured).

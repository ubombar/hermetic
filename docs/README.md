# Hermetic

This document describes Hermetic for the coding agents that will implement it. It explains why Hermetic exists, how it works, which design decisions were made and why, and the exact interface to implement. Everything is described in prose and tables. Precise requirements are in `docs/REQUIREMENTS.md`; implementation details are in `docs/DESIGN.md`.

**Status: frozen.** Changes to this document require the researcher's approval.

## 1. Context

Hermetic is built for one researcher who wants to test research hypotheses quickly with the help of autonomous AI agents.

| Aspect | Situation |
|---|---|
| Machine | A single macOS machine running Docker Desktop. Everything runs locally; there is no cloud deployment. |
| Reference material | Reports, documentation and notes written by the researcher, including notes on how data was gathered and how to access external data sources. |
| Typical outputs | JSON, Parquet, CSV and PNG files, and Markdown reports. |
| Agent | Claude Code, running autonomously in a container, managed by the researcher from the Claude app through Remote Control. |

The researcher wants agents to explore, write analysis scripts and produce results with little supervision, while still being able to trust and trace every result that is kept. Low friction for both the researcher and the agent matters more than strict guarantees.

## 2. Problem

Conventional agent environments give no guarantees about where a result came from:

- **Reproducibility.** A figure may have been produced by a script that was later changed or deleted, with dependencies that were never recorded.
- **Execution provenance.** There is no record proving that a result was produced by a particular piece of code, from particular inputs, at all.
- **Integrity.** An agent with write access can modify existing results or the material they were computed from.
- **Isolation.** Concurrent research tasks can interfere with each other's files.

As a result, agent-produced research cannot be trusted or independently verified.

## 3. Proposed solution

Hermetic is a small command-line tool that provisions an isolated environment for each research task and controls how results get published.

The core idea is to separate **working** from **publishing**:

- **Working** is free and untrusted. Inside its container the agent may explore, write code, run anything and iterate as often as it likes. Nothing it produces there counts as a result.
- **Publishing** is controlled. A result exists only if the agent submits a git commit, the human has Hermetic execute that commit in a fresh container with only the inputs it declared, Hermetic records the provenance, and the human accepts the outcome. Accepted results go into the **history**, which is immutable and readable by every task.

The **research task** is the unit of work. Containers and agent sessions are disposable resources attached to a task; the task's workspace, submissions and the history are persistent and survive any container being removed.

Two principles guide every design choice:

- **Use existing tools.** Docker for isolation and the system environment, uv for Python, git for code identity, tmux for the agent session, plain files and directories for state and communication. Hermetic adds as little custom machinery as possible.
- **Keep work off the agent.** Every mechanical step (validation, packaging, numbering, safe file writes, bookkeeping) is done by `hermetic-agent` or the host, never by instructions the agent must follow. The agent runs one command to test and one to submit, and can focus on the research and engineering problem itself.

### Non-goals

| Non-goal | Meaning |
|---|---|
| Production platform | One user, one machine, local Docker. |
| Agent harness or workflow engine | Hermetic provisions environments; Claude Code does the research. |
| Container or session management | Hermetic only brings a task's container up and down. Everything else (inspecting, restarting, pausing containers; managing Claude sessions) is done with Docker and the Claude app. |
| Image building | The container image is built once from the Dockerfile in this repository and tagged locally. Hermetic never builds images. |
| Servers or daemons | Nothing runs on the host between commands. Nothing happens until the human runs a command. |
| Messaging system | The agent submits by writing a file; the human answers through the agent's Claude Code session. |
| Network sandboxing | Containers use Docker's default networking. |
| Concurrency coordination | Tasks may run at the same time; the human decides when. |
| Package caching | Every run installs its dependencies from scratch. |

## 4. How it works

### 4.1 Concepts

| Concept | Definition |
|---|---|
| Task | One research question. Owns a workspace, Claude Code state and its submissions. Exists until removed with `hermetic task rm`. |
| Workspace | The task's working directory, a git repository fully writable by the agent. |
| Agent container | A disposable container in which Claude Code runs inside tmux. Removing it loses nothing. |
| Submission | A git commit the agent asks Hermetic to execute, numbered per task: `v1`, `v2`, `v3`, … The number is assigned by `hermetic-agent submit`. |
| Run | The execution of a submission by Hermetic in a fresh, one-shot run container. Each submission is run at most once. |
| History | The read-only collection of everything tasks may build on: accepted submissions with their artifacts, plus any material the researcher adds. |
| Artifacts | The output files of an accepted submission. |
| Provenance | The record of how a submission's artifacts were produced (section 4.8). |
| Research context | Instructions, objectives and rules for the agent, stored in the task's `CLAUDE.md`. |

**Naming rule.** Task names are `snake_case`: lowercase letters, digits and `_`, starting with a letter, at most 48 characters. Submission versions are `v` followed by a positive integer without leading zeros. Hermetic validates every name and every path before using it.

### 4.2 The history

The history lives on the host at `.hermetic/history/` and is mounted read-only at `/hermetic/history` in every agent container.

| Path in the history | Managed by | Contents |
|---|---|---|
| `tasks/<task>/submissions/v<N>/` | Hermetic (`sub accept`) | The accepted submission `v<N>`: `code/` (the committed code), `manifest.yml`, `provenance.yml`, `logs/`. |
| `tasks/<task>/artifacts/v<N>/` | Hermetic (`sub accept`) | The artifacts of `v<N>`: all declared output files and directories, with their paths relative to the output directory preserved. |
| Anything else (for example `docs/`, `files/`) | The researcher | Free-form material: documentation, data descriptions, notes on data access, datasets. Not enforced by Hermetic. |

Only accepted submissions appear under `tasks/`, so version numbers can have gaps (for example `v1` rejected, `v2` and `v3` accepted). Hermetic makes everything it writes under `tasks/` read-only and never modifies it afterwards. The researcher may edit their own material at any time; provenance records the hash of every input actually used.

### 4.3 The agent's workflow

1. On startup, the agent reads its research context in `~/.claude/CLAUDE.md`, checks `/hermetic/runs/` for outcomes of earlier submissions, and reads relevant material in `/hermetic/history/`.
2. It writes code in `/workspace`, runs it as often as it likes (for example `uv run main.py`, with outputs going to `/workspace/out`) and commits to git.
3. When a result is ready, it makes sure `main.py` and `manifest.yml` are at the workspace root, commits, and runs `hermetic-agent test`. This checks the commit and runs it the way the host would, reporting problems such as missing inputs or missing outputs. It repeats until the test passes. Long tests run in the background.
4. It runs `hermetic-agent submit`, which assigns the next version number, writes the submission and returns immediately. It tells the researcher that the submission is ready and continues working or waits.
5. When a one-line message arrives in its session, it reads the outcome: under `/hermetic/runs/rejected/v<N>/` for a failure or rejection (logs, reason), or under `/hermetic/history/tasks/<task>/` for an acceptance. It acts on it, typically by fixing the code and submitting again.
6. If it cannot reach the goal, it stops and tells the researcher why instead of retrying indefinitely.

These rules are written into the `CLAUDE.md` template (section 6.6).

### 4.4 The human's workflow

1. Once: build and tag the image from this repository's Dockerfile. Once per project: `hermetic init`, then fill in `.hermetic.yml` and `.hermetic.secrets.env`, and put material into `.hermetic/history/` (for example `docs/`).
2. Per research question: `hermetic task create <task>`, edit the task's `CLAUDE.md`, then `hermetic container up <task>`. The agent is then managed from the Claude app through Remote Control.
3. When the agent reports a submission: `hermetic sub ps` to see it, `hermetic sub run <task> <version>` to execute it. If the run fails, the submission is rejected automatically and the agent is notified.
4. Review a successful run with `hermetic sub inspect <task> <version>` and `hermetic sub logs <task> <version>`, then `hermetic sub accept <task> <version>` or `hermetic sub reject <task> <version> --reason <text>`. The agent is notified either way.
5. `hermetic container down <task>` to stop the agent; `hermetic container up <task>` later starts a new session on the same workspace. `hermetic task rm <task>` when the question is closed; its accepted submissions stay in the history.

### 4.5 Communication between agent and host

There are exactly two channels.

| Direction | Mechanism | Details |
|---|---|---|
| Agent to host | Submission file | `hermetic-agent submit` writes a git bundle of `HEAD` to `/hermetic/submissions/v<N>.bundle`. The host picks it up the next time any `hermetic` command runs (section 4.7). |
| Host to agent | Runs mount and session pointer | Every submission's state and outcome is visible to the agent under `/hermetic/runs/`. When a submission is accepted or rejected (including automatic rejection after a failed run), the host also types one line into the agent's Claude Code session. |

The session pointer:

- is sent with `docker exec <container> tmux send-keys -t hermetic -l '<line>'`, followed by a separate `send-keys -t hermetic Enter`;
- is sent only if the agent container is running and the pane's current command (`tmux display -p -t hermetic '#{pane_current_command}'`) is not a shell (`bash`, `sh`, `zsh`), meaning Claude Code is still running;
- is skipped otherwise, without error; the agent finds the outcome under `/hermetic/runs/` at its next startup;
- is suppressed by `--quiet` on the host command.

| Event | Line |
|---|---|
| Run failed | `Hermetic: v<N> rejected because the run failed; see /hermetic/runs/rejected/v<N>/` |
| Rejected | `Hermetic: v<N> rejected; see /hermetic/runs/rejected/v<N>/` |
| Accepted | `Hermetic: v<N> accepted; see /hermetic/history/tasks/<task>/` |

### 4.6 Submission lifecycle

A submission's state is the directory it is in under the task's runs directory: `waiting/`, `accepted/` or `rejected/`. Within `waiting/`, the file `status.yml` records the run status.

| State | Run status | Meaning | State-changing host commands |
|---|---|---|---|
| waiting | `not_run` | Ingested; the bundle is stored and the commit is in the host mirror. | `sub run`, `sub reject` |
| waiting | `running` | The run container is executing. | `task rm --force` |
| waiting | `succeeded` | The run succeeded; outputs await review. | `sub accept`, `sub reject` |
| accepted | | Final. Code, provenance and logs are in `history/tasks/<task>/submissions/v<N>/`, artifacts in `history/tasks/<task>/artifacts/v<N>/`. | none |
| rejected | | Final. Rejected by the researcher, rejected automatically because the run failed, or invalid at ingest. Outputs are deleted; the record, logs and reason are kept. | none |

`sub inspect` and `sub logs` work in every state.

**When a run succeeds.** A run succeeds if and only if `main.py` exits with code 0 and every declared output exists (as a regular file, or as a directory containing only regular files and directories). Anything else in the output directory, including symlinks and special files, is deleted when the run is finished. A failed run moves the submission to `rejected/` with the reason `run failed` and the cause (exit code or missing outputs). To retry after a transient failure, the agent submits the same commit again; it gets a new version number.

**Finishing a run.** Run containers are started detached and labelled (section 6.3). `sub run` waits for its container; pressing Ctrl-C stops waiting but not the run. Every `hermetic` command, including a waiting `sub run`, finishes any run container that has exited, using one procedure:

1. Read the exit code with `docker inspect`.
2. Save `docker logs` into the submission's `logs/` directory.
3. Clean the output directory and decide success as described above.
4. Hash the output files and write `record.yml` with the provenance.
5. On success, set the run status to `succeeded`. On failure, delete the outputs and move the submission to `rejected/` with the reason.
6. Remove the run container.
7. On failure, send the session pointer.

A run that hangs is stopped by the human with `docker stop`; the next `hermetic` command then finishes it as failed.

**Locking.** Ingest, finishing runs and every state change happen while holding an exclusive lock on `.hermetic/lock` (`flock`). Waiting for a run container does not hold the lock.

### 4.7 Ingest

Every `hermetic` command first ingests new submissions from every task's drop directory, `.hermetic/tasks/<task>/submissions/`:

1. Ignore anything that is not a regular file named `v<N>.bundle` (temporary files written by `hermetic-agent submit` have other names; symlinks are ignored).
2. If version `v<N>` already exists in the task's runs directory, reject the file as a duplicate (see below).
3. Verify the bundle: it must have no prerequisites and exactly one head.
4. Fetch it into the host mirror `.hermetic/mirror.git` under the ref `refs/hermetic/<task>/v<N>`, with object checking enabled (`transfer.fsckObjects`). The ref keeps the commit from ever being garbage-collected.
5. Create `runs/waiting/v<N>/`, move the bundle into it, and write `status.yml` with the commit hash, the submission time and run status `not_run`.

If a file fails steps 2 to 4, it is moved to `runs/rejected/invalid_<timestamp>_v<N>/` together with a `reason.txt`, which the agent can read under `/hermetic/runs/rejected/`.

The host never runs git inside the agent's workspace, whose configuration and hooks the agent controls; it only reads bundles.

### 4.8 The submission

A submission is the whole workspace at a commit. The following files must be at the workspace root:

| File | Purpose |
|---|---|
| `main.py` | Entry point. Hermetic executes it in the run container. |
| `manifest.yml` | Describes the submission: description, methodology, inputs, outputs. |
| `pyproject.toml` | Python dependencies. |
| `uv.lock` | Locked dependencies. Only registry and pinned git sources are allowed; local paths and editable sources are refused. |
| `.python-version` | Pins the Python interpreter. |

Any other files in the commit are available to `main.py` (for example modules it imports).

Example `manifest.yml`:

```yaml
description: Median RTT per country from the March campaign.
methodology: >
  Aggregates the cleaned ping measurements per destination country and
  reports median and IQR of RTT.
inputs:
  - tasks/rtt_study/artifacts/v2/ping_cleaned.parquet
  - docs/data_collection.md
outputs:
  - rtt_by_country.parquet
  - figures/
```

| Field | Required | Meaning |
|---|---|---|
| `description` | yes | One or two sentences on what the submission produces. |
| `methodology` | yes | How the result is computed. |
| `inputs` | no | Paths of files or directories relative to `/hermetic/history`, without `..` or a leading `/`. Each must exist. |
| `outputs` | yes, at least one | Paths of files or directories relative to `$HERMETIC_OUT_DIR`, without `..` or a leading `/`. A trailing `/` denotes a directory. |

Only declared inputs are mounted in a run, each read-only at the same path as in the agent container (`/hermetic/history/<path>`), so code that works for the agent works unchanged in the run. Only declared outputs are kept.

`main.py` never hardcodes the output location. It reads `HERMETIC_OUT_DIR` (full list of variables in section 6.4):

| Context | `HERMETIC_OUT_DIR` |
|---|---|
| Agent container | `/workspace/out` (git-ignored) |
| `hermetic-agent test` | A fresh temporary directory |
| Run container | `/hermetic/out` |

### 4.9 Trust, integrity and provenance

The agent, and all code it writes, including the code executed in run containers, is treated as untrusted. The agent never receives the Docker socket.

| Area | Protection |
|---|---|
| Submissions | Each submission is a commit stored in the host mirror under its own ref at ingest. A commit hash identifies content exactly and git verifies it. After ingest, the agent changing or deleting files or rewriting its history has no effect. |
| Agent's repository | The host never runs git inside the workspace; it only reads bundles. |
| History | Mounted read-only in every container. Everything Hermetic writes under `history/tasks/` is made read-only on the host. |
| Outputs | Only declared outputs are kept; symlinks and special files are refused; nothing is copied by following links. |
| Python packages | No package cache is shared between containers. Each run installs its locked dependencies into its own fresh environment outside the read-only workspace. |
| Claude Code | Runs without permission prompts (`--dangerously-skip-permissions`), as the non-root user. The container is the security boundary. |

**Provenance.** Every run's `record.yml` contains:

| Group | Recorded items |
|---|---|
| Submission | Task, version, full commit hash, submission time, tree listing of the archived code. |
| Environment | Docker image name and ID, platform, Python and uv versions, CPU and memory limits. |
| Inputs | Every declared input path with the SHA-256 of each file it contains. |
| Execution | Start and end time, exit code. Logs are stored next to the record. |
| Outputs | Path, size and SHA-256 of each output file. |

Results are not guaranteed to be byte-identical across re-runs: files may embed timestamps, and computations can be nondeterministic.

**Known gap (accepted trade-off).** Containers have network access. A run can read data from the network, including external data sources described in the researcher's notes, and provenance does not capture what was read there. Provenance records what was declared and mounted, not everything that was read. A proxy or similar control may be added later.

## 5. Design decisions

| Decision | Rationale | Rejected alternatives |
|---|---|---|
| Publishing requires an explicit submission executed by Hermetic. | A record produced by the agent about itself proves nothing; only an execution the agent does not control can be trusted. | Wrapping `uv run` to record every execution: the agent can always run code another way. |
| The agent never creates accepted results; the host does. | Keeps the trust boundary at the host. | Letting the agent write directly into the history. |
| Mechanical steps live in `hermetic-agent` and the host, not in agent instructions. | The agent should spend its effort on research, not bookkeeping; tools are reliable where instructions are not. | Documenting procedures for the agent to follow. |
| No servers or daemons; the human triggers runs. | Minimal moving parts; the human reviews every result anyway. | An HTTP server on the host; a background process that runs submissions automatically; a mailbox polled by a watcher. |
| A submission is a git bundle, read by the host and stored in a host-only mirror. | Self-verifying content; reading a bundle avoids running git inside a repository the agent controls; the mirror keeps submissions safe from the agent rewriting its history. | A tarball made by the agent; the host fetching from the agent's repository; create-only files (not enforceable on Docker Desktop bind mounts). |
| Submissions are numbered `v1`, `v2`, … per task, and the number is also the version in the history. | One number to remember; easy for humans and agents to read. | Naming submissions by commit hash; separate publish names and version sequences. |
| A submission's state is the directory it is in (`waiting`, `accepted`, `rejected`). | The state is visible with `ls`, to the researcher and the agent alike. | A state field in a database or a single records directory. |
| A failed run rejects the submission automatically; each submission runs at most once. | Two final outcomes and no attempt bookkeeping; a retry is just a new submission. | Multiple attempts per submission. |
| One history directory holds accepted submissions and the researcher's material. | One place for everything a task may build on; maximum flexibility and low friction. | Separate mounts for documents and published runs; an import command for documents. |
| Inputs are declared as paths in the history. | Simple, flexible, and obvious to an agent; works for accepted artifacts and the researcher's material alike. | Typed input references (published run names, database tables). |
| Host-to-agent feedback is a read-only runs mount plus a one-line tmux pointer. | Uses Claude Code's own session; full details live in files, so a missed message loses nothing. | A messaging layer; multi-line messages typed into the session. |
| Fixed `main.py` and `manifest.yml` at the workspace root. | Simplest possible convention. The agent is asked (not forced) to keep one submission open at a time. | Multiple submission directories; a configurable command in the manifest. |
| A YAML manifest describes the submission. | Records metadata and declared inputs and outputs. | Nix flakes: cannot express research metadata and add heavy tooling. |
| uv for Python, together with a fixed Docker image. | `uv.lock` plus the image ID pin what matters for Python analysis code. | Nix for system tools. |
| The image is built from this repository's Dockerfile and tagged locally; Hermetic never builds. | Building is a one-time manual step; Hermetic only instantiates containers. | A build command in Hermetic; pulling from a registry (possible later without design changes). |
| Hermetic only provides `container up` and `container down`. | Inspecting, restarting and pausing containers is Docker's job; sessions are managed from the Claude app. | Wrapping Docker's lifecycle commands; resuming Claude sessions across containers. |
| No package cache. | A shared cache could be poisoned by the agent; isolating it added complexity. | Shared cache; split agent and run caches. |
| No run timeout. | Without a daemon nothing can enforce it reliably; the human stops a hung run with `docker stop`. | A timeout enforced by the host. |
| `hermetic-agent` has only `test` and `submit`, both performing the same checks. | Fast feedback for the agent without extra commands. | Separate `verify`, `status`, `logs` and `wait` commands. |
| The research context lives in `~/.claude/CLAUDE.md`, not in the workspace. | It is never part of a submission. | A `CLAUDE.md` in the workspace. |
| Claude Code state is a per-task directory mounted as its configuration directory. | The researcher's own Claude configuration is never exposed. | Mounting the researcher's own Claude directory. |
| Everything lives under `.hermetic/` in the project root, with `.hermetic.yml` at the root. | The whole setup can be copied and moved; the configuration stays visible. | Global state in the user's home directory. |
| Default Docker networking. | The agent needs the Anthropic API, package registries and the researcher's data sources; restrictions add complexity. | Network sandboxing (possibly later through a proxy). |
| Docker-style noun–verb CLI with `snake_case` names. | Familiar and organized; one naming convention everywhere. | A flat list of commands; mixed naming. |

## 6. Interface

### 6.1 `hermetic` (host, used by the human)

Commands follow Docker's noun–verb style: `ps` lists active items and `-a` lists all, `inspect` shows details, `rm` deletes. Every command first ingests new submissions (section 4.7) and finishes exited run containers (section 4.6). Submissions are addressed as `<task> <version>`, for example `rtt_study v3`. Commands exit with 0 on success and non-zero on error, printing the error to stderr.

| Command | Purpose |
|---|---|
| `hermetic init` | Create `.hermetic.yml` and `.hermetic.secrets.env` templates, the `.hermetic/` layout (including `history/tasks/`), and `.gitignore` entries for `.hermetic/` and `.hermetic.secrets.env` in the current directory. |
| `hermetic task create <task>` | Create the task's directories, the workspace from the template with an initial commit, and `CLAUDE.md` from the template (section 6.6). |
| `hermetic task rm <task> [--force]` | Remove the task's agent container, `.hermetic/tasks/<task>/` (workspace, Claude state, drop directory, runs) and the mirror refs `refs/hermetic/<task>/*`. Accepted submissions in `history/tasks/<task>/` remain. Refused while a run is in progress unless `--force`, which stops and removes the run container first. |
| `hermetic task ps [-a]` | Tasks whose agent container is running, with the number of waiting submissions. `-a` lists all tasks. |
| `hermetic container up <task>` | Start the agent container detached (section 6.3) with Claude Code running in tmux session `hermetic`, without permission prompts and with Remote Control enabled. If the image does not exist locally, fail with a message to build it. If the container is already running, do nothing. |
| `hermetic container down <task>` | Stop and remove the agent container. All task state is kept. |
| `hermetic sub ps [-a]` | Waiting submissions of all tasks. `-a` includes accepted and rejected ones. Columns: task, version, state, run status, submitted, description. |
| `hermetic sub run <task> <version> [--quiet]` | Run a waiting submission whose run status is `not_run`, and wait for it. On failure, reject it automatically and send the session pointer. |
| `hermetic sub logs <task> <version> [-f]` | Run logs. `-f` follows a running submission. |
| `hermetic sub inspect <task> <version>` | Status, manifest, outputs and provenance. |
| `hermetic sub accept <task> <version> [--quiet]` | Accept a waiting submission whose run succeeded: copy it into the history and send the session pointer. |
| `hermetic sub reject <task> <version> --reason <text> [--quiet]` | Reject a waiting submission that is not running. The reason is required. Send the session pointer. |

**Accepting.** `sub accept` writes `history/tasks/<task>/submissions/v<N>/` (`code/`, `manifest.yml`, `provenance.yml` copied from `record.yml`, `logs/`) and `history/tasks/<task>/artifacts/v<N>/` (the output files), each through a temporary directory renamed into place, makes both read-only, then moves the submission to `runs/accepted/v<N>/`, deleting its copies of code and outputs there.

**Rejecting.** `sub reject` deletes the submission's outputs, writes the reason into `status.yml` and moves the submission to `runs/rejected/v<N>/`.

### 6.2 `hermetic-agent` (inside the agent container, used by the agent)

| Command | Purpose |
|---|---|
| `hermetic-agent test` | Perform the submission checks on `HEAD`, then run it the way the host would: export the commit into a fresh temporary directory, install the locked dependencies into a fresh environment, and run `main.py` with a fresh temporary `HERMETIC_OUT_DIR`. Report the exit code, declared outputs that are missing and files produced but not declared. Best-effort: it cannot detect use of undeclared inputs, since the agent container sees the whole history. |
| `hermetic-agent submit` | Perform the submission checks on `HEAD`, determine the next version number (one more than the highest version found in `/hermetic/submissions/` and `/hermetic/runs/`), write a git bundle of `HEAD` to a temporary file in `/hermetic/submissions/`, rename it to `v<N>.bundle`, and return immediately with a message naming the version and saying that the researcher will run and review it. |

Submission checks performed by both commands:

- No uncommitted changes in the workspace.
- `main.py`, `manifest.yml`, `pyproject.toml`, `uv.lock` and `.python-version` exist at the root of the commit.
- `manifest.yml` is valid: required fields present, paths relative without `..` or a leading `/`.
- Every declared input exists under `/hermetic/history/`.
- `uv.lock` contains no local or editable sources.

Both commands print a human-readable report to stdout and exit with 0 on success and non-zero on failure. The host repeats the checks at `sub run`; the agent-side checks are a convenience, not a guarantee.

### 6.3 Containers and volumes

Both kinds of container use the image named in `.hermetic.yml` and run as the image's non-root user `hermetic`.

| Container | Docker name | Labels |
|---|---|---|
| Agent container | `hermetic_<task>` | `hermetic.role=agent`, `hermetic.task=<task>` |
| Run container | `hermetic_run_<task>_v<N>` | `hermetic.role=run`, `hermetic.task=<task>`, `hermetic.version=v<N>` |

**Agent container.** Working directory `/workspace`. The container's main process keeps it alive independently of Claude Code; if Claude Code exits, the tmux pane falls back to a shell.

| Host path | Container path | Mode | Purpose and use |
|---|---|---|---|
| `.hermetic/tasks/<task>/workspace/` | `/workspace` | rw | The task's git repository. The agent writes code here, commits, and keeps `main.py` and `manifest.yml` at the root. `out/` is git-ignored and receives outputs of the agent's own runs. |
| `.hermetic/history/` | `/hermetic/history` | ro | Accepted submissions and artifacts of all tasks, and the researcher's material. The agent reads it and declares inputs from it. |
| `.hermetic/tasks/<task>/runs/` | `/hermetic/runs` | ro | This task's submissions by state: `waiting/`, `accepted/`, `rejected/`. The agent reads outcomes, logs and reasons here. |
| `.hermetic/tasks/<task>/submissions/` | `/hermetic/submissions` | rw | Drop directory. Only `hermetic-agent submit` writes here. |
| `.hermetic/tasks/<task>/claude/` | `/home/hermetic/.claude` | rw | Claude Code configuration directory (`CLAUDE_CONFIG_DIR`), including `CLAUDE.md`. |

**Run container.** One per submission. It installs the locked dependencies with `uv sync --locked --no-install-project` into an environment outside `/workspace` (`UV_PROJECT_ENVIRONMENT`), then runs `main.py` with that environment's Python, with `/workspace` as the working directory. CPU and memory limits from `.hermetic.yml` are applied when set.

| Host path | Container path | Mode | Purpose and use |
|---|---|---|---|
| `.hermetic/tasks/<task>/runs/waiting/v<N>/code/` | `/workspace` | ro | The submitted commit, archived from the host mirror. |
| `.hermetic/history/<path>` (each declared input) | `/hermetic/history/<path>` | ro | Declared inputs only, at the same paths as in the agent container. |
| `.hermetic/tasks/<task>/runs/waiting/v<N>/out/` | `/hermetic/out` | rw | Output files. Only declared outputs are kept. |

### 6.4 Environment variables

| Variable | Set in | Meaning |
|---|---|---|
| `HERMETIC_TASK` | Agent, test, run | The task name. |
| `HERMETIC_OUT_DIR` | Agent, test, run | Directory for output files (values in section 4.8). |
| `CLAUDE_CODE_OAUTH_TOKEN` | Agent | Claude Code authentication, created once with `claude setup-token`, taken from `.hermetic.secrets.env`. |
| `CLAUDE_CONFIG_DIR` | Agent | `/home/hermetic/.claude`, the mounted per-task state directory. |

### 6.5 Files on disk

All paths are relative to the project root. Copying `.hermetic.yml`, `.hermetic.secrets.env` and `.hermetic/` moves the whole setup.

| Path | Written by | Purpose |
|---|---|---|
| `.hermetic.yml` | Researcher (template from `init`) | Configuration (section 6.7). No secrets. |
| `.hermetic.secrets.env` | Researcher (template from `init`) | `CLAUDE_CODE_OAUTH_TOKEN`. Git-ignored. |
| `.hermetic/lock` | Every command | Lock file (section 4.6). |
| `.hermetic/mirror.git/` | Ingest | Host-only repository with one ref per submission. |
| `.hermetic/history/tasks/<task>/submissions/v<N>/` | `sub accept` | Accepted submission: `code/`, `manifest.yml`, `provenance.yml`, `logs/`. Read-only. |
| `.hermetic/history/tasks/<task>/artifacts/v<N>/` | `sub accept` | Artifacts of the accepted submission. Read-only. |
| `.hermetic/history/<anything else>` | Researcher | Free-form material. |
| `.hermetic/tasks/<task>/workspace/` | `task create`, then the agent | The task's git repository. |
| `.hermetic/tasks/<task>/claude/` | `task create`, then Claude Code | Claude Code state and `CLAUDE.md`. |
| `.hermetic/tasks/<task>/submissions/` | `hermetic-agent submit` | Drop directory for `v<N>.bundle`; emptied by ingest. |
| `.hermetic/tasks/<task>/runs/waiting/v<N>/` | Ingest, `sub run`, finishing a run | `bundle`, `status.yml`, `code/`, `out/`, `logs/`, `record.yml`. |
| `.hermetic/tasks/<task>/runs/accepted/v<N>/` | `sub accept` | `bundle`, `status.yml`, `record.yml`, `logs/`. |
| `.hermetic/tasks/<task>/runs/rejected/v<N>/` | `sub reject`, finishing a failed run | `bundle`, `status.yml` with the reason, `record.yml` and `logs/` if the submission was run. |
| `.hermetic/tasks/<task>/runs/rejected/invalid_<timestamp>_v<N>/` | Ingest | An invalid submission file and `reason.txt`. |

Fields of `status.yml`, which the agent reads:

| Field | Meaning |
|---|---|
| `task` | Task name. |
| `version` | `v<N>`. |
| `commit` | Full commit hash. |
| `submitted` | Time of ingest (UTC, ISO 8601). |
| `run_status` | One of `not_run`, `running`, `succeeded`, `failed`. |
| `reason` | Rejection reason, when rejected. |
| `decided` | Time of acceptance or rejection (UTC, ISO 8601). |

### 6.6 Templates written by Hermetic

| Template | Written by | Contents |
|---|---|---|
| Workspace | `task create` | `main.py` that writes a placeholder output to `$HERMETIC_OUT_DIR`; `manifest.yml` declaring it; `pyproject.toml`; `uv.lock` generated with the image's uv; `.python-version`; `.gitignore` containing `out/` and `.venv/`. Committed as the initial commit. |
| `CLAUDE.md` | `task create` | A section for the researcher to fill in (objectives, hypotheses, material to use), followed by fixed rules: the workflow of section 4.3; the meaning of `/workspace`, `/hermetic/history`, `/hermetic/runs`, `/hermetic/submissions` and `HERMETIC_OUT_DIR`; declare inputs as paths in the history; run `hermetic-agent test` before `hermetic-agent submit` and run long tests in the background; keep one submission open at a time; check `/hermetic/runs/` at startup; if the goal cannot be reached, stop and explain instead of retrying indefinitely. |
| `.hermetic.yml` | `init` | All settings of section 6.7 with comments. |
| `.hermetic.secrets.env` | `init` | `CLAUDE_CODE_OAUTH_TOKEN=` placeholder. |

### 6.7 Configuration (`.hermetic.yml`)

| Key | Meaning |
|---|---|
| `image` | Local image used for agent and run containers, for example `hermetic-agent:dev`. |
| `run.cpus` | Optional CPU limit for run containers. |
| `run.memory` | Optional memory limit for run containers, for example `16g`. |

## 7. Later and status

**Later.**

- Re-running an accepted submission and comparing the result with its artifacts.
- Pulling the image from a registry instead of building it locally.
- A network proxy to control and record what runs read from the network.

**Status.** README frozen. Next documents:

- `docs/REQUIREMENTS.md`: precise functional and non-functional requirements.
- `docs/DESIGN.md`: implementation design.

Assumptions to verify with small experiments before or during `docs/DESIGN.md`:

- Claude Code runs in a container with token authentication and `CLAUDE_CONFIG_DIR` on a mounted directory.
- Remote Control can be enabled when Claude Code is started non-interactively in tmux.
- `tmux send-keys` reliably delivers a line to Claude Code's interface.

Earlier versions of this document are kept in `docs/archive/`.

# Hermetic

This document describes Hermetic for the coding agents that will implement it. It explains why Hermetic exists, how it works, which design decisions were made and why, and the exact interface to implement. Everything is described in prose and tables; when a detail is not specified here, it is deferred to `docs/DESIGN.md`.

## 1. Context

Hermetic is built for one researcher who wants to test research hypotheses quickly with the help of autonomous AI agents.

| Aspect | Situation |
|---|---|
| Machine | A single macOS machine running Docker Desktop. Everything runs locally; there is no cloud deployment. |
| Reference material | Reports and documentation written by the researcher in Markdown. |
| Typical outputs | JSON, Parquet, CSV and PNG files, and Markdown reports. |
| Agent | Claude Code, running autonomously in a container, managed by the researcher from the Claude app through Remote Control. |

The researcher wants agents to explore, write analysis scripts and produce results with little supervision, while still being able to trust and trace every result that is kept.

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
- **Publishing** is controlled. A result exists only if the agent submits a git commit, the human has Hermetic execute that commit in a fresh container with only the inputs it declared, Hermetic records the provenance, and the human accepts the outcome. Published results are immutable and readable by every task.

The **research task** is the unit of work. Containers and agent sessions are disposable resources attached to a task; the task's workspace, submissions and published results are persistent and survive any container being removed.

Two principles guide every design choice:

- **Use existing tools.** Docker for isolation and the system environment, uv for Python, git for code identity, tmux for the agent session, plain files for communication. Hermetic adds as little custom machinery as possible.
- **Keep work off the agent.** Every mechanical step (validation, packaging, safe file writes, bookkeeping) is done by `hermetic-agent` or the host, never by instructions the agent must follow. The agent runs one command to test and one to submit, and can focus on the research and engineering problem itself.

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
| Submission | A git commit the agent asks Hermetic to execute. Delivered as a git bundle file named after the commit's full hash. |
| Run (attempt) | One execution of a submission by Hermetic, in a fresh one-shot run container. A failed submission can be run again; each execution is a new attempt numbered 1, 2, … |
| Published run | An accepted run, published as `<name>@<n>` where `<n>` is a version number. Immutable and readable by every task. Its outputs are files. |
| Provenance | The record of how a run was produced (section 4.8). |
| Research context | Instructions, objectives and rules for the agent, stored in the task's `CLAUDE.md`. |

**Naming rule.** Task names and run names are `snake_case`: lowercase letters, digits and `_`, starting with a letter, at most 48 characters. Hermetic validates every name and every output path before using it in a file path.

### 4.2 The agent's workflow

1. On startup, the agent reads its research context in `~/.claude/CLAUDE.md`, checks `/hermetic/results/` for outcomes of earlier submissions, and reads relevant material in `/hermetic/docs/` and `/hermetic/runs/`.
2. It writes code in `/workspace`, runs it as often as it likes (for example `uv run main.py`, with outputs going to `/workspace/out`) and commits to git.
3. When a result is ready, it makes sure `main.py` and `manifest.yml` are at the workspace root, commits, and runs `hermetic-agent test`. This checks the commit and runs it the way the host would, reporting problems such as missing or undeclared outputs. It repeats until the test passes. Long tests run in the background.
4. It runs `hermetic-agent submit`, which writes the submission and returns immediately. It tells the researcher that a submission is ready and continues working or waits.
5. When a one-line message arrives in its session pointing to `/hermetic/results/…`, it reads the outcome there: failure logs, a rejection reason, or the name of the published run. It acts on it, typically by fixing the code and submitting a new commit.
6. If it cannot reach the goal, it stops and tells the researcher why instead of retrying indefinitely.

These rules are written into the `CLAUDE.md` template (section 6.6).

### 4.3 The human's workflow

1. Once: build and tag the image from this repository's Dockerfile. Once per project: `hermetic init`, then fill in `.hermetic.yml` and `.hermetic.secrets.env`, and put reports into `.hermetic/docs/`.
2. Per research question: `hermetic task create <task>`, edit the task's `CLAUDE.md`, then `hermetic container up <task>`. The agent is then managed from the Claude app through Remote Control.
3. When the agent reports a submission: `hermetic sub ps` to see it, `hermetic sub run <sha>` to execute it. If the run fails, the agent is notified automatically.
4. Review a successful run with `hermetic sub inspect <sha>` and `hermetic sub logs <sha>`, then `hermetic sub accept <sha>` or `hermetic sub reject <sha> --reason <text>`. The agent is notified either way.
5. `hermetic container down <task>` to stop the agent; `hermetic container up <task>` later starts a new session on the same workspace. `hermetic task rm <task>` when the question is closed; published runs remain.

### 4.4 Communication between agent and host

There are exactly two channels.

| Direction | Mechanism | Details |
|---|---|---|
| Agent to host | Submission file | `hermetic-agent submit` writes a git bundle of `HEAD` to `/hermetic/submissions/<full-sha>`. The host picks it up the next time any `hermetic` command runs (section 4.7). |
| Host to agent | Results mount and session pointer | Every outcome is written to the task's records, which the agent reads at `/hermetic/results/`. When a submission fails, is accepted or is rejected, the host also types one line into the agent's Claude Code session, for example `Hermetic: submission a1b2c3d4 failed (attempt 1); see /hermetic/results/<full-sha>/`. |

The session pointer:

- is sent with `docker exec <container> tmux send-keys -t hermetic -l '<line>'`, followed by a separate `send-keys -t hermetic Enter`;
- is sent only if the agent container is running and the pane's current command (`tmux display -p -t hermetic '#{pane_current_command}'`) is not a shell (`bash`, `sh`, `zsh`), meaning Claude Code is still running;
- is skipped otherwise, without error; the agent finds the outcome in `/hermetic/results/` at its next startup;
- is suppressed by `--quiet` on the host command.

Pointer texts:

| Event | Line |
|---|---|
| Attempt failed | `Hermetic: submission <sha8> failed (attempt <k>); see /hermetic/results/<full-sha>/` |
| Accepted | `Hermetic: submission <sha8> accepted as <name>@<n>; see /hermetic/runs/<name>@<n>/` |
| Rejected | `Hermetic: submission <sha8> rejected; see /hermetic/results/<full-sha>/` |

### 4.5 Submission lifecycle

| State | Meaning | State-changing host commands | Next states |
|---|---|---|---|
| pending | Ingested: the bundle is stored and the commit is in the host mirror. | `sub run`, `sub reject` | running, rejected |
| running | An attempt is executing in a run container. | `task rm --force` | succeeded, failed |
| failed | The latest attempt failed. Its logs are kept. | `sub run` (new attempt), `sub reject` | running, rejected |
| succeeded | The latest attempt succeeded and awaits review. | `sub accept`, `sub reject` | accepted, rejected |
| accepted | Final. Outputs are published as `<name>@<n>`. | none | none |
| rejected | Final. Output files are deleted; the record and the reason are kept. | none | none |

`sub inspect` and `sub logs` work in every state. Before ingest, a submission is only a file in the task's drop directory and has no state.

**When an attempt succeeds.** An attempt succeeds if and only if `main.py` exits with code 0 and every declared output file exists as a regular file. Anything else in the output directory (undeclared files, symlinks, special files, directories not containing declared outputs) is deleted when the attempt is finished. If the exit code is 0 but a declared output is missing or is not a regular file, the attempt fails.

**Finishing an attempt.** Run containers are started detached and labelled (section 6.3). `sub run` waits for its container; pressing Ctrl-C stops waiting but not the run. Every `hermetic` command, including a waiting `sub run`, finishes any run container that has exited, using one procedure:

1. Read the exit code with `docker inspect`.
2. Save `docker logs` into the attempt's `logs/` directory.
3. Clean the output directory and decide success as described above.
4. Hash the output files and write `record.yml` with the provenance.
5. Update `submission.yml` (state, attempt number).
6. Remove the run container.
7. If the attempt failed, send the session pointer.

A run that hangs is stopped by the human with `docker stop`; the next `hermetic` command then finishes it as failed.

**Locking.** Ingest, finishing attempts and every state change happen while holding an exclusive lock on `.hermetic/lock` (`flock`). Waiting for a run container does not hold the lock.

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
  Aggregates the cleaned ping measurements per destination country and
  reports median and IQR of RTT.
inputs:
  - run: ping_cleaned@2
outputs:
  - rtt_by_country.parquet
  - rtt_by_country.png
```

| Field | Required | Meaning |
|---|---|---|
| `name` | yes | Name under which the run is published if accepted. Follows the naming rule. |
| `description` | yes | One or two sentences on what the submission produces. |
| `methodology` | yes | How the result is computed. |
| `inputs[].run` | no | A published run `<name>@<n>`. Mounted read-only at `/hermetic/runs/<name>@<n>/` during the run. |
| `outputs[]` | yes, at least one | File paths relative to `$HERMETIC_OUT_DIR`, without `..` or a leading `/`. |

Only declared input runs are mounted in a run. Only declared outputs are collected.

`main.py` never hardcodes the output location. It reads `HERMETIC_OUT_DIR` (full list of variables in section 6.4):

| Context | `HERMETIC_OUT_DIR` |
|---|---|
| Agent container | `/workspace/out` (git-ignored) |
| `hermetic-agent test` | A fresh temporary directory |
| Run container | `/hermetic/out` |

### 4.7 Ingest

Every `hermetic` command first ingests new submissions from every task's drop directory, `.hermetic/tasks/<task>/submissions/`:

1. Ignore anything that is not a regular file named with exactly 40 lowercase hex characters (temporary files written by `hermetic-agent submit` have other names; symlinks are ignored).
2. If the commit was already ingested for this task, delete the file and stop.
3. Verify the bundle: it must have no prerequisites and its single head must be the commit named by the file.
4. Fetch it into the host mirror `.hermetic/mirror.git` under the ref `refs/hermetic/<task>/<full-sha>`, with object checking enabled (`transfer.fsckObjects`). The ref keeps the commit from ever being garbage-collected.
5. Copy the bundle to `.hermetic/records/<task>/<full-sha>/bundle`, write `submission.yml` with state `pending` and the time it was first seen, and delete the file from the drop directory.

If verification fails, the file is moved to `.hermetic/records/<task>/invalid/` with a text file stating the reason, which the agent can read at `/hermetic/results/invalid/`.

The host never runs git inside the agent's workspace, whose configuration and hooks the agent controls; it only reads bundles.

### 4.8 Trust, integrity and provenance

The agent, and all code it writes, including the code executed in run containers, is treated as untrusted. The agent never receives the Docker socket.

| Area | Protection |
|---|---|
| Submissions | A full commit hash identifies content exactly and git verifies it, so a submitted hash cannot mean different code. After ingest, the agent deleting files or rewriting its history has no effect. |
| Agent's repository | The host never runs git inside the workspace; it only reads bundles. |
| Files | Published runs are mounted read-only and made read-only on the host. Only declared outputs are collected; symlinks and special files are refused; nothing is copied by following links. |
| Python packages | No package cache is shared between containers. Each run installs its locked dependencies into its own fresh environment outside the read-only workspace. |
| Claude Code | Runs without permission prompts (`--dangerously-skip-permissions`), as the non-root user. The container is the security boundary. |

**Provenance.** Every attempt's `record.yml` contains:

| Group | Recorded items |
|---|---|
| Code | Full commit hash, tree listing of the archived code. |
| Environment | Docker image name and ID, platform, Python and uv versions, CPU and memory limits. |
| Inputs | Declared published runs with the hash of their `provenance.yml`. |
| Execution | Start and end time, exit code. Logs are stored next to the record. |
| Outputs | Path, size and SHA-256 of each output file. |

Results are not guaranteed to be byte-identical across re-runs: files may embed timestamps, and computations can be nondeterministic.

**Known gap.** Containers have network access, so a run could fetch undeclared data from the internet. Provenance records what was granted, not everything that was read.

## 5. Design decisions

| Decision | Rationale | Rejected alternatives |
|---|---|---|
| Publishing requires an explicit submission executed by Hermetic. | A record produced by the agent about itself proves nothing; only an execution the agent does not control can be trusted. | Wrapping `uv run` to record every execution: the agent can always run code another way. |
| The agent never creates published results; the host does. | Keeps the trust boundary at the host. | Letting the agent publish files directly into a shared directory. |
| Mechanical steps live in `hermetic-agent` and the host, not in agent instructions. | The agent should spend its effort on research, not bookkeeping; tools are reliable where instructions are not. | Documenting procedures for the agent to follow. |
| No servers or daemons; the human triggers runs. | Minimal moving parts; the human reviews every result anyway. | An HTTP server on the host; a background process that runs submissions automatically; a mailbox polled by a watcher. |
| A submission is a git bundle named after the full commit hash. | The hash is self-verifying, so the file needs no protection against modification or deletion; reading a bundle avoids running git inside a repository the agent controls. | A tarball made by the agent (not self-verifying); a file containing only the hash, with the host fetching from the agent's repository (exposes the host to the agent's git configuration and hooks); create-only files (not enforceable on Docker Desktop bind mounts). |
| One host-only mirror repository with one ref per submission. | Submissions survive the agent rewriting or deleting its history. | Archiving directly from the agent's workspace. |
| Host-to-agent feedback is a read-only results mount plus a one-line tmux pointer. | Uses Claude Code's own session; full details live in files, so a missed message loses nothing. | A messaging layer; multi-line messages typed into the session. |
| Fixed `main.py` and `manifest.yml` at the workspace root. | Simplest possible convention. The agent is asked (not forced) to keep one submission open at a time. | Multiple submission directories; a configurable command in the manifest. |
| A YAML manifest describes the submission. | Records metadata and declared inputs and outputs. | Nix flakes: cannot express research metadata and add heavy tooling. |
| uv for Python, together with a fixed Docker image. | `uv.lock` plus the image ID pin what matters for Python analysis code. | Nix for system tools. |
| The image is built from this repository's Dockerfile and tagged locally; Hermetic never builds. | Building is a one-time manual step; Hermetic only instantiates containers. | A build command in Hermetic; pulling from a registry (possible later without design changes). |
| Hermetic only provides `container up` and `container down`. | Inspecting, restarting and pausing containers is Docker's job; sessions are managed from the Claude app. | Wrapping Docker's lifecycle commands; resuming Claude sessions across containers. |
| No package cache. | A shared cache could be poisoned by the agent; isolating it added complexity. | Shared cache; split agent and run caches. |
| No run timeout. | Without a daemon nothing can enforce it reliably; the human stops a hung run with `docker stop`. | A timeout enforced by the host. |
| A failed submission can be run again as a new attempt. | Transient failures should not force a new commit. | One run per submission. |
| Run names are global with increasing versions (`name@1`, `name@2`). | Simple; a later task can supersede an earlier result. Provenance records which task published each version. | Names prefixed with the task; refusing names already used. |
| `hermetic-agent` has only `test` and `submit`, both performing the same checks. | Fast feedback for the agent without extra commands. | Separate `verify`, `status`, `logs` and `wait` commands. |
| The research context lives in `~/.claude/CLAUDE.md`, not in the workspace. | It is never part of a submission. | A `CLAUDE.md` in the workspace. |
| Claude Code state is a per-task directory mounted as its configuration directory. | The researcher's own Claude configuration is never exposed. | Mounting the researcher's own Claude directory. |
| The researcher's documents are a read-only directory, not published runs. | Every published run comes from an executed commit. | An `import` command that publishes documents as runs. |
| Everything lives under `.hermetic/` in the project root, with `.hermetic.yml` at the root. | The whole setup can be copied and moved; the configuration stays visible. | Global state in the user's home directory. |
| Default Docker networking. | The agent needs the Anthropic API and package registries; restrictions add complexity. | Network sandboxing. |
| Docker-style noun–verb CLI with `snake_case` names. | Familiar and organized; one naming convention everywhere. | A flat list of commands; mixed naming. |

## 6. Interface

### 6.1 `hermetic` (host, used by the human)

Commands follow Docker's noun–verb style: `ps` lists active items and `-a` lists all, `inspect` shows details, `rm` deletes. Every command first ingests new submissions (section 4.7) and finishes exited run containers (section 4.5). Wherever `<sha>` appears, a unique prefix of at least 7 characters is accepted; if a prefix matches in several tasks, `<task>/<sha>` is required. Commands exit with 0 on success and non-zero on error, printing the error to stderr.

| Command | Purpose |
|---|---|
| `hermetic init` | Create `.hermetic.yml` and `.hermetic.secrets.env` templates, the `.hermetic/` layout, and `.gitignore` entries for `.hermetic/` and `.hermetic.secrets.env` in the current directory. |
| `hermetic task create <task>` | Create the task's directories, the workspace from the template with an initial commit, and `CLAUDE.md` from the template (section 6.6). |
| `hermetic task rm <task> [--force]` | Remove the task's agent container, `.hermetic/tasks/<task>/`, `.hermetic/records/<task>/` and the mirror refs `refs/hermetic/<task>/*`. Published runs remain. Refused while an attempt is running unless `--force`, which stops and removes the run container first. |
| `hermetic task ps [-a]` | Tasks whose agent container is running, with the number of pending and succeeded submissions. `-a` lists all tasks. |
| `hermetic container up <task>` | Start the agent container detached (section 6.3) with Claude Code running in tmux session `hermetic`, without permission prompts and with Remote Control enabled. If the image does not exist locally, fail with a message to build it. If the container is already running, do nothing. |
| `hermetic container down <task>` | Stop and remove the agent container. All task state is kept. |
| `hermetic sub ps [-a]` | Pending, running and succeeded submissions. `-a` includes failed, accepted and rejected. Columns: task, short sha, name, state, latest attempt, first seen. |
| `hermetic sub run <sha> [--quiet]` | Run a pending or failed submission as a new attempt and wait for it. On failure, send the session pointer. |
| `hermetic sub logs <sha> [-f]` | Logs of the latest attempt. `-f` follows a running attempt. |
| `hermetic sub inspect <sha>` | Submission record, attempts, outputs and provenance. |
| `hermetic sub accept <sha> [--as <name>] [--quiet]` | Publish a succeeded submission as `<name>@<n>`, where the name comes from the manifest unless `--as` is given and `<n>` is the highest existing version of that name plus 1. Send the session pointer. |
| `hermetic sub reject <sha> --reason <text> [--quiet]` | Reject a pending, failed or succeeded submission. The reason is required. Send the session pointer. |
| `hermetic run ps` | List published runs. |
| `hermetic run inspect <name@n>` | Show a published run with its provenance. |

**Publishing (`sub accept`).** Copy the latest attempt's output files and code into `.hermetic/runs/<name>@<n>/` through a temporary directory renamed into place, copy `record.yml` to `provenance.yml`, make the directory read-only, and update `submission.yml`.

### 6.2 `hermetic-agent` (inside the agent container, used by the agent)

| Command | Purpose |
|---|---|
| `hermetic-agent test` | Perform the submission checks on `HEAD`, then run it the way the host would: export the commit into a fresh temporary directory, install the locked dependencies into a fresh environment, and run `main.py` with a fresh temporary `HERMETIC_OUT_DIR`. Report the exit code, declared outputs that are missing and files produced but not declared. Best-effort: it cannot detect use of undeclared inputs, since the agent container sees every published run. |
| `hermetic-agent submit` | Perform the submission checks on `HEAD`, then write a git bundle of it to a temporary file in `/hermetic/submissions/`, rename it to `<full-sha>` and return immediately with a message that the researcher will run and review it. |

Submission checks performed by both commands:

- No uncommitted changes in the workspace.
- `main.py`, `manifest.yml`, `pyproject.toml`, `uv.lock` and `.python-version` exist at the root of the commit.
- `manifest.yml` is valid: required fields present, names follow the naming rule, output paths are relative without `..`.
- Declared input runs exist in `/hermetic/runs/`.
- `uv.lock` contains no local or editable sources.

Both commands print a human-readable report to stdout and exit with 0 on success and non-zero on failure. The host repeats the checks at `sub run`; the agent-side checks are a convenience, not a guarantee.

### 6.3 Containers and volumes

Both kinds of container use the image named in `.hermetic.yml` and run as the image's non-root user.

| Container | Docker name | Labels |
|---|---|---|
| Agent container | `hermetic_<task>` | `hermetic.role=agent`, `hermetic.task=<task>` |
| Run container | `hermetic_run_<task>_<sha8>_<k>` | `hermetic.role=run`, `hermetic.task=<task>`, `hermetic.sha=<full-sha>`, `hermetic.attempt=<k>` |

**Agent container.** Working directory `/workspace`. The container's main process keeps it alive independently of Claude Code; if Claude Code exits, the tmux pane falls back to a shell.

| Host path | Container path | Mode | Purpose and use |
|---|---|---|---|
| `.hermetic/tasks/<task>/workspace/` | `/workspace` | rw | The task's git repository. The agent writes code here, commits, and keeps `main.py` and `manifest.yml` at the root. `out/` is git-ignored and receives outputs of the agent's own runs. |
| `.hermetic/runs/` | `/hermetic/runs` | ro | All published runs. The agent reads them to learn from past work and declares them as inputs. |
| `.hermetic/docs/` | `/hermetic/docs` | ro | The researcher's reports and documentation. |
| `.hermetic/records/<task>/` | `/hermetic/results` | ro | This task's submission records and invalid submissions. The agent reads outcomes here. |
| `.hermetic/tasks/<task>/submissions/` | `/hermetic/submissions` | rw | Drop directory. Only `hermetic-agent submit` writes here. |
| `.hermetic/tasks/<task>/claude/` | `/home/hermetic/.claude` | rw | Claude Code configuration directory (`CLAUDE_CONFIG_DIR`), including `CLAUDE.md`. |

**Run container.** One per attempt. It installs the locked dependencies with `uv sync --locked --no-install-project` into an environment outside `/workspace` (`UV_PROJECT_ENVIRONMENT`), then runs `main.py` with that environment's Python, with `/workspace` as the working directory. CPU and memory limits from `.hermetic.yml` are applied when set.

| Host path | Container path | Mode | Purpose and use |
|---|---|---|---|
| `.hermetic/records/<task>/<full-sha>/<k>/code/` | `/workspace` | ro | The submitted commit, archived from the host mirror. |
| `.hermetic/runs/<name>@<n>/` (each declared input run) | `/hermetic/runs/<name>@<n>` | ro | Declared input runs only. |
| `.hermetic/records/<task>/<full-sha>/<k>/out/` | `/hermetic/out` | rw | Output files. Only declared outputs are kept. |

A published run directory has the layout `out/` (the output files), `code/` (the code that produced them) and `provenance.yml`.

### 6.4 Environment variables

| Variable | Set in | Meaning |
|---|---|---|
| `HERMETIC_TASK` | Agent, test, run | The task name. |
| `HERMETIC_OUT_DIR` | Agent, test, run | Directory for output files (values in section 4.6). |
| `CLAUDE_CODE_OAUTH_TOKEN` | Agent | Claude Code authentication, created once with `claude setup-token`, taken from `.hermetic.secrets.env`. |
| `CLAUDE_CONFIG_DIR` | Agent | `/home/hermetic/.claude`, the mounted per-task state directory. |

### 6.5 Files on disk

All paths are relative to the project root. Copying `.hermetic.yml`, `.hermetic.secrets.env` and `.hermetic/` moves the whole setup.

| Path | Written by | Purpose |
|---|---|---|
| `.hermetic.yml` | Researcher (template from `init`) | Configuration (section 6.7). No secrets. |
| `.hermetic.secrets.env` | Researcher (template from `init`) | `CLAUDE_CODE_OAUTH_TOKEN`. Git-ignored. |
| `.hermetic/lock` | Every command | Lock file (section 4.5). |
| `.hermetic/docs/` | Researcher | Reports and documentation. |
| `.hermetic/tasks/<task>/workspace/` | `task create`, then the agent | The task's git repository. |
| `.hermetic/tasks/<task>/claude/` | `task create`, then Claude Code | Claude Code state and `CLAUDE.md`. |
| `.hermetic/tasks/<task>/submissions/` | `hermetic-agent submit` | Drop directory; emptied by ingest. |
| `.hermetic/mirror.git/` | Ingest | Host-only repository with one ref per submission. |
| `.hermetic/records/<task>/invalid/` | Ingest | Bundles that failed verification, with the reason. |
| `.hermetic/records/<task>/<full-sha>/bundle` | Ingest | Copy of the submitted bundle. |
| `.hermetic/records/<task>/<full-sha>/submission.yml` | Ingest and state changes | Submission state (fields below). |
| `.hermetic/records/<task>/<full-sha>/<k>/record.yml` | Finishing an attempt | Provenance of attempt `<k>`. |
| `.hermetic/records/<task>/<full-sha>/<k>/code/` | `sub run` | Archive of the commit taken from the mirror. |
| `.hermetic/records/<task>/<full-sha>/<k>/out/` | Run container | Output files. Deleted on reject. |
| `.hermetic/records/<task>/<full-sha>/<k>/logs/` | Finishing an attempt | Output of `docker logs`. |
| `.hermetic/runs/<name>@<n>/` | `sub accept` | Published run: `out/`, `code/`, `provenance.yml`. Read-only. |

Fields of `submission.yml`, which the agent reads:

| Field | Meaning |
|---|---|
| `sha` | Full commit hash. |
| `task` | Task name. |
| `name` | Name from the manifest. |
| `first_seen` | Time of ingest (UTC, ISO 8601). |
| `state` | One of `pending`, `running`, `failed`, `succeeded`, `accepted`, `rejected`. |
| `attempts` | Number of attempts so far; the latest is in directory `<attempts>/`. |
| `reason` | Rejection reason, when rejected. |
| `published_as` | `<name>@<n>`, when accepted. |

### 6.6 Templates written by Hermetic

| Template | Written by | Contents |
|---|---|---|
| Workspace | `task create` | `main.py` that writes a placeholder output to `$HERMETIC_OUT_DIR`; `manifest.yml` declaring it; `pyproject.toml`; `uv.lock` generated with the image's uv; `.python-version`; `.gitignore` containing `out/` and `.venv/`. Committed as the initial commit. |
| `CLAUDE.md` | `task create` | A section for the researcher to fill in (objectives, hypotheses, material to use), followed by fixed rules: the workflow of section 4.2; the meaning of `/workspace`, `/hermetic/runs`, `/hermetic/docs`, `/hermetic/results` and `HERMETIC_OUT_DIR`; run `hermetic-agent test` before `hermetic-agent submit` and run long tests in the background; keep one submission open at a time; check `/hermetic/results/` at startup; if the goal cannot be reached, stop and explain instead of retrying indefinitely. |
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

- `hermetic run reproduce <name@n>` re-runs a published run and compares it with the original. A reproduction passes if the run succeeds and produces the same declared outputs; differing file hashes are reported as warnings.
- Pulling the image from a registry instead of building it locally.

**Status.** Design phase. Next documents:

- `docs/REQUIREMENTS.md`: precise functional and non-functional requirements.
- `docs/DESIGN.md`: implementation design.

Assumptions to verify with small experiments before or during `docs/DESIGN.md`:

- Claude Code runs in a container with token authentication and `CLAUDE_CONFIG_DIR` on a mounted directory.
- Remote Control can be enabled when Claude Code is started non-interactively in tmux.
- `tmux send-keys` reliably delivers a line to Claude Code's interface.

Earlier versions of this document are kept in `docs/archive/`.

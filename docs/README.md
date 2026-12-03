# Hermetic

This document describes Hermetic for the coding agents that will implement it. It explains why Hermetic exists, how it works, which design decisions were made and why, and the exact interface to implement. Everything is described in prose and tables. Precise requirements are in `docs/REQUIREMENTS.md`; implementation details are in `docs/DESIGN.md`. A previous design, in which agents ran inside Docker containers, is retired and kept in `docs/archive/container-agent/` for reference only.

## 1. Context

Hermetic is built for one researcher who wants to test research hypotheses quickly with the help of autonomous AI agents.

| Aspect | Situation |
|---|---|
| Machine | A single macOS machine. Everything runs locally. There is no Docker and no cloud deployment. |
| Agent | Claude Code, running autonomously on the researcher's machine with the researcher's own login, steered from the terminal or from the Claude app through Remote Control. |
| Reference material | Reports, documentation and notes written by the researcher, including notes on how data was gathered and how to access external data sources. |
| Typical outputs | JSON, Parquet, CSV and PNG files, and Markdown reports. |

The researcher wants agents to work on research questions with little supervision, while still being able to trust and trace every result that is kept and to build new work on accepted results. Low friction and a working system soon matter more than strict guarantees.

## 2. Problem

Conventional agent environments give no guarantees about where a result came from:

- **Reproducibility.** A figure may have been produced by a script that was later changed or deleted, with dependencies that were never recorded.
- **Execution provenance.** There is no record proving that a result was produced by a particular piece of code, from particular inputs, at all.
- **Integrity.** An agent can modify existing results or the material they were computed from.
- **Isolation.** Concurrent research tasks can interfere with each other's files.

As a result, agent-produced research cannot be trusted or independently verified.

## 3. Proposed solution

Hermetic is a small set of commands that set up a folder per research task, run each task's final analysis in a controlled way, and share accepted tasks with later ones.

- Each **task** is one research question, worked on by one Claude Code session in the task's own **workspace** folder. Claude Code's built-in sandbox confines the agent's writes to that folder.
- When the agent is done, `hermetic run` executes the task's `main.py` in a clean environment with only the inputs it declared, and records the provenance. Only what this run produces counts as the task's **artifacts**.
- The researcher reviews the code and artifacts and **accepts** or **rejects** the task. An accepted task is frozen and **shared**: every other task's workspace gets a read-only link to it.
- A separate **coordinator** Claude Code session, started by the researcher in the project root, runs Hermetic's commands on the researcher's behalf and talks to the task sessions through Claude Code's cross-session messaging.

Two principles guide every design choice:

- **Use existing tools.** Claude Code's sandbox, permission rules, Remote Control and cross-session messaging; uv for Python; git as a good practice in workspaces; plain files and symbolic links for state and sharing. Hermetic adds as little custom machinery as possible.
- **Keep work off the agent.** Mechanical steps (validation, snapshots, hashing, bookkeeping, linking) are done by `hermetic`, not by instructions the agent must follow. The agent's job is the research: explore, analyse, and leave a runnable `main.py`.

### Non-goals

| Non-goal | Meaning |
|---|---|
| Production platform | One user, one machine. |
| Agent harness or workflow engine | Hermetic sets up folders and runs; Claude Code does the research. |
| Containers and OS sandboxes for runs | No Docker, no virtual machines, no `sandbox-exec`. The agent is confined by Claude Code's sandbox; runs are not confined (section 4.9). |
| Versioning within a task | A task produces one result. Running again replaces the previous run. A follow-up is a new task that builds on the accepted one. |
| Servers or daemons | Nothing runs between commands. |
| Session management | Hermetic starts a task's Claude Code session; everything else about sessions is done with Claude Code and the Claude app. |
| Fine-grained network control | Task sessions get a configurable list of allowed domains; runs are not restricted. |

## 4. How it works

### 4.1 Concepts

| Concept | Definition |
|---|---|
| Task | One research question. Has a workspace, a `meta.yml`, and after a run, `code/`, `artifacts/` and `run.log`. Has a status (section 4.5). |
| Workspace | The folder where the task's agent works: a git repository with `main.py`, `manifest.yml`, `pyproject.toml`, `uv.lock` and `.python-version`, plus `CLAUDE.md` and the sandbox settings. |
| Task session | The Claude Code session working on one task, started with `hermetic start <task>`, sandboxed to the workspace. |
| Coordinator session | A Claude Code session the researcher starts in the project root. Not sandboxed. Runs Hermetic's commands for the researcher and messages task sessions. |
| Run | `hermetic run`: executing the workspace's `main.py` from a snapshot, in a fresh environment, with only declared inputs linked. Produces `code/`, `artifacts/`, `run.log` and the provenance in `meta.yml`. |
| Artifacts | Everything the run's `main.py` writes to its output directory. |
| Shared task | An accepted task linked read-only into every other workspace under `.tasks/<task>`. |
| Docs | The researcher's own material in `.hermetic/docs/`, linked read-only into every workspace as `.docs`. |

**Naming rule.** Task names are `snake_case`: lowercase letters, digits and `_`, starting with a letter, at most 48 characters.

### 4.2 Sessions

| | Coordinator session | Task session (one per task) |
|---|---|---|
| Role | The researcher's lab manager: creates tasks, runs and reviews them, accepts or rejects, relays outcomes. Does no research. | The researcher on one question: explores, writes code, leaves a runnable `main.py`. |
| Started with | `cd <root> && claude --remote-control hermetic` | `hermetic start <task>`, which runs Claude Code in the workspace with `--remote-control <task>`, the task's settings file (`--settings`) and the environment variable `HERMETIC_TASK=<task>` |
| Working folder | `<root>` | `.hermetic/tasks/<task>/workspace/` |
| Sandbox | None. It must write `.hermetic/`. It acts for the researcher and is trusted. | Claude Code's sandbox: writes only inside the workspace. |
| Hermetic commands it uses | All | `hermetic run`, `hermetic fail`, `hermetic status`, for its own task |
| Name in the Claude app and for messages | `hermetic` | the task name |

The researcher can talk to any session directly, in its terminal or from the Claude app.

### 4.3 Layout

All paths are relative to the project root.

| Path | Written by | Contents |
|---|---|---|
| `.hermetic.yml` | researcher (template from `init`) | Configuration (section 6.5). |
| `.hermetic/COORDINATOR.md` | `init` | Instructions for the coordinator session, imported by the root `CLAUDE.md`. |
| `.hermetic/docs/` | researcher | Reports, notes, data descriptions. |
| `.hermetic/tasks/<task>/workspace/` | the task's agent | The task's working folder (section 4.1). |
| `.hermetic/tasks/<task>/workspace/.tasks/<other>` | Hermetic | Read-only link to each shared task. |
| `.hermetic/tasks/<task>/workspace/.docs` | Hermetic | Read-only link to `.hermetic/docs/`. |
| `.hermetic/tasks/<task>/claude-settings.json` | Hermetic | Claude Code settings for the task session (section 6.4). Outside the workspace, so the agent cannot change them. |
| `.hermetic/tasks/<task>/meta.yml` | Hermetic | Status, description, reason, provenance of the latest run. |
| `.hermetic/tasks/<task>/code/` | `hermetic run` | Snapshot of the workspace that was run. |
| `.hermetic/tasks/<task>/artifacts/` | `hermetic run` | What `main.py` produced. |
| `.hermetic/tasks/<task>/run.log` | `hermetic run` | Output of the run. |

Only the task's agent writes its workspace, and only Hermetic writes everything else under `.hermetic/tasks/`. When a task reaches a final status, Hermetic makes its whole folder read-only.

### 4.4 Workflow

1. **Set up once.** `hermetic init` in the project root. Put material into `.hermetic/docs/`. Start the coordinator: `claude --remote-control hermetic`.
2. **Create a task.** The researcher asks the coordinator, which runs `hermetic new <task>` and writes the research brief into the task's `CLAUDE.md` with the researcher.
3. **Start the agent.** `hermetic start <task>` starts Claude Code in the workspace, sandboxed, named after the task.
4. **Work.** The agent explores (reading `.tasks/` and `.docs/`), writes code, commits, and keeps `main.py` and `manifest.yml` runnable. The researcher or the coordinator may steer it at any time.
5. **Finish.** When the agent has a result, it runs `hermetic run`. If the run fails, it fixes the code and runs again; each run replaces the previous one. When a run succeeds, the task becomes `ready` and the agent messages the coordinator. If the agent cannot reach the goal, it runs `hermetic fail --reason <text>` and messages the coordinator.
6. **Review.** The researcher inspects the task (code, queries, artifacts, `run.log`, `meta.yml`), helped by the coordinator, and decides.
7. **Decide.** The coordinator runs `hermetic accept <task>` or `hermetic reject <task> --reason <text>` and messages the agent. Accepting freezes and shares the task; rejecting freezes it without sharing. The task session ends.
8. **Unshare if needed.** `hermetic unshare <task>` removes an accepted task's links from all workspaces and records it in `meta.yml`; `hermetic share <task>` restores them.

### 4.5 Task status

| Status | Meaning | Commands that change it |
|---|---|---|
| `working` | The agent is working. The latest run, if any, failed. | `run` (to `ready` on success), `fail` |
| `ready` | The latest run succeeded; awaiting review. | `run` (again), `accept`, `reject`, `fail` |
| `failed` | Final. The agent could not reach the goal ("couldn't do"). Reason recorded. Frozen. | none |
| `accepted` | Final. Frozen. Shared unless unshared. | `share`, `unshare` (visibility only) |
| `rejected` | Final. Frozen. Not shared. Reason recorded. | none |

A failed run does not change a `ready` task back to `working` silently: `run` always sets the status from the latest run's result.

### 4.6 The run

`hermetic run [<task>]`, called by the task's agent from its workspace or by the coordinator:

1. Refuses unless the task is `working` or `ready`.
2. Checks the workspace: `main.py`, `manifest.yml`, `pyproject.toml`, `uv.lock` and `.python-version` exist; the manifest is valid; every declared input exists.
3. Takes a snapshot of the workspace into a fresh `code/` (excluding `.tasks`, `.docs`, `.git`, `.venv`, `out/` and anything git ignores), replacing the previous snapshot, and records the hash of every file.
4. Prepares a fresh run directory containing the snapshot and **only the declared inputs**, linked at the same relative paths as in the workspace (`.tasks/<other>/...`, `.docs/...`), and an empty output directory.
5. Installs the locked dependencies with uv into a fresh environment inside the run directory and runs `main.py` there, with `HERMETIC_OUT_DIR` set to the output directory.
6. On exit code 0 with every declared output present, copies the outputs to a fresh `artifacts/` and sets the status to `ready`. Otherwise it keeps the status `working`, and `artifacts/` is emptied.
7. Writes `run.log` and the provenance (section 4.8) to `meta.yml`, and prints a summary.

Artifacts come only from the recorded snapshot, no matter who starts the run. The agent cannot modify `code/`, `artifacts/` or `meta.yml` afterwards, because its own sandbox forbids writes outside the workspace.

### 4.7 The manifest

```yaml
description: Median RTT per country from the March campaign.
methodology: >
  Aggregates the cleaned ping measurements per destination country and
  reports median and IQR of RTT.
inputs:
  - .tasks/ping_cleaning/artifacts/ping_cleaned.parquet
  - .docs/data_collection.md
outputs:
  - rtt_by_country.parquet
  - figures/
```

| Field | Required | Meaning |
|---|---|---|
| `description` | yes | One or two sentences on what the task produces. |
| `methodology` | yes | How the result is computed. |
| `inputs` | no | Paths under `.tasks/` or `.docs/` in the workspace, without `..`. Each must exist. |
| `outputs` | yes, at least one | Paths relative to `$HERMETIC_OUT_DIR`, without `..` or a leading `/`. A trailing `/` denotes a directory. |

`main.py` reads inputs at their declared relative paths and writes outputs to the directory named by `HERMETIC_OUT_DIR`. When the agent runs `main.py` itself while working, `HERMETIC_OUT_DIR` is not set and `main.py` should default to `out/` (git-ignored).

### 4.8 Provenance

After every run, `meta.yml` records:

| Group | Items |
|---|---|
| Code | Hash of every file in `code/`; the workspace's git commit and whether it had uncommitted changes, if it is a git repository. |
| Inputs | Every declared input with the hash of each file it contains. |
| Environment | Python and uv versions, macOS version. |
| Execution | Start and end time, exit code, who started it (agent or coordinator). |
| Outputs | Path, size and hash of each artifact. |

### 4.9 Trust and integrity

| Area | Protection |
|---|---|
| The agent's writes | Claude Code's sandbox confines the agent's shell commands (and every program they start) to the workspace, enforced by macOS. Permission rules deny Claude's own file tools outside it. The sandbox must be available or the session does not start, and commands may never be run outside it on the agent's request. |
| The agent's settings | Passed by `hermetic start` from a file outside the workspace, so the agent cannot change them. |
| Shared tasks and docs | Linked read-only. Writes through the links fall outside the workspace and are blocked by the sandbox; the files are also made read-only as a second line of defence. |
| Hermetic's records | `meta.yml`, `code/`, `artifacts/` and `run.log` are outside the workspace, so the agent cannot change them. |
| Hermetic commands | Only `hermetic run` and `hermetic fail` run outside the agent's sandbox, without prompts; anything combined with them (`&&`, `;`, `$(…)`, pipes, redirections) is forced back into the sandbox. Every other `hermetic` command run by the agent stays inside the sandbox and fails. When run by a task session, Hermetic takes the task from `HERMETIC_TASK`, set at start, never from the working directory or the arguments, and refuses to act on any other task. |
| The run | Only declared inputs are linked into the run directory. The run itself is not confined (see known gaps). |
| Final tasks | Frozen read-only. |
| Messages | Task sessions may message other sessions. The coordinator treats messages from task sessions as information and runs `accept` or `reject` only on the researcher's decision. |

**Known gaps (accepted trade-offs).**

- Reads are not restricted: an agent, and a run, can read any file the researcher can read, including undeclared inputs by absolute path and other tasks that are not shared. Provenance records what was declared, not everything that was read.
- Network access: task sessions reach only the domains listed in `.hermetic.yml`; runs have unrestricted network access.
- The researcher's own Claude login is used by every session.
- A task session can message any of the researcher's sessions, not only the coordinator.
- Runs are not confined. `hermetic run` executes the agent's `main.py` as the researcher, outside the agent's sandbox, so a malicious or buggy `main.py` could write anywhere the researcher can, including other tasks and `meta.yml` files. This is accepted for the first version; confining runs is future work.

## 5. Design decisions

| Decision | Rationale | Rejected alternatives |
|---|---|---|
| Agents run locally in Claude Code, sandboxed to their workspace. | Remote Control requires a full Claude login, and one login cannot be shared by several containers because refresh tokens rotate. Local sessions use the researcher's login and just work. | Agents in Docker containers (retired design); one login per container; running Claude locally with commands sent over SSH (no enforced isolation). |
| No Docker and no OS sandbox for runs. | A working first version matters most; runs execute directly. | Docker only for runs; `sandbox-exec` (deprecated by Apple). |
| One result per task, no versions. | A task is one question with one outcome; a follow-up is a new task. | Numbered submissions and versions per task. |
| The agent may start the run itself. | The agent can finish its task on its own; artifacts still come only from the recorded snapshot. | Only the coordinator may run. |
| A coordinator Claude session and cross-session messaging connect researcher and agents. | Uses Claude Code's own features; no messaging machinery in Hermetic. | Notifications typed into tmux; a results folder polled by the agent. |
| Sharing by read-only symbolic links in each workspace. | The agent sees everything it may build on where it works; no copies. | A separate history folder; copying accepted results. |
| Whole tasks are shared, not just artifacts. | Code, queries and provenance are as useful to later tasks as the outputs. | Sharing only artifacts. |
| `unshare` and `share` for accepted tasks. | The researcher can withdraw a result without destroying it. | Deleting tasks. |
| Final tasks are frozen. | A shared result never changes under the tasks that use it. | Reopening tasks. |
| `main.py` and `manifest.yml` at the workspace root. | Simplest convention; easy for an agent. | Configurable entry points. |
| Inputs are declared as paths under `.tasks/` and `.docs/`. | Obvious to an agent; only declared inputs are linked into a run. | Typed references. |
| One `hermetic` command; task inferred from the working directory. | The agent runs `hermetic run` without arguments. | Separate agent and host commands. |
| Everything under `.hermetic/`, configuration in `.hermetic.yml` at the root. | The whole setup can be copied and moved. | State in the home directory. |

## 6. Interface

### 6.1 Commands

When run by a task session (`HERMETIC_TASK` is set), `<task>` may be omitted and must not name another task. When run by the coordinator or the researcher, `<task>` is required. Commands exit with 0 on success and non-zero on error, printing the error to stderr.

| Command | Used by | Purpose |
|---|---|---|
| `hermetic init` | researcher | Create `.hermetic.yml`, `.hermetic/` (`docs/`, `tasks/`), `.hermetic/COORDINATOR.md`, and an import of it in the root `CLAUDE.md`. Never overwrites existing files. |
| `hermetic new <task> [--brief <text>]` | coordinator | Create the task: workspace from the template (git repository with an initial commit), `CLAUDE.md` with the brief, the task's settings file, links to shared tasks and docs, `meta.yml` with status `working`. |
| `hermetic start <task>` | researcher | Start Claude Code in the task's workspace with `--remote-control <task>`, `--settings` pointing to the task's settings file, the configured model, and `HERMETIC_TASK=<task>`, in the current terminal. Refused for final tasks. |
| `hermetic run [<task>]` | agent, coordinator | Run the task (section 4.6). |
| `hermetic fail [<task>] --reason <text>` | agent, coordinator | Mark the task `failed` and freeze it. |
| `hermetic accept <task>` | coordinator | Mark a `ready` task `accepted`, freeze it, and link it into every workspace. |
| `hermetic reject <task> --reason <text>` | coordinator | Mark a `ready` task `rejected` and freeze it. |
| `hermetic unshare <task>` | coordinator | Remove an accepted task's links from every workspace and record `shared: false`. |
| `hermetic share <task>` | coordinator | Restore an unshared accepted task's links and record `shared: true`. |
| `hermetic status [<task>]` | everyone | Without a task: one line per task (name, status, shared, last run). With a task: its `meta.yml` in readable form. |

Whenever a task is created, accepted, shared or unshared, Hermetic refreshes the `.tasks/` links and the settings files of every task that is not frozen.

### 6.2 `meta.yml`

| Field | Meaning |
|---|---|
| `task` | Task name. |
| `created` | Creation time (UTC, ISO 8601). |
| `status` | `working`, `ready`, `failed`, `accepted` or `rejected`. |
| `shared` | For accepted tasks: whether the task is linked into other workspaces. |
| `reason` | Reason given for `fail` or `reject`. |
| `decided` | Time of the final status. |
| `description`, `methodology` | Copied from the manifest at the latest run. |
| `run` | Provenance of the latest run (section 4.8), absent before the first run. |

### 6.3 Workspace template

Written by `hermetic new`:

| File | Contents |
|---|---|
| `main.py` | Writes a placeholder output to `$HERMETIC_OUT_DIR` (default `out/`). |
| `manifest.yml` | Declares that output. |
| `pyproject.toml`, `uv.lock`, `.python-version` | A minimal uv project. |
| `.gitignore` | `out/`, `.venv/`, `.tasks`, `.docs`. |
| `CLAUDE.md` | The research brief, followed by fixed rules (below). |

Fixed rules in `CLAUDE.md`: work only in the workspace; what `.tasks/` and `.docs/` are and that they are read-only; declare every input as a path under them; keep `main.py` and `manifest.yml` runnable and write outputs to `$HERMETIC_OUT_DIR`; commit work to git; when done, run `hermetic run`, fix and repeat until it succeeds, then message the `hermetic` session that the task is ready; if the goal cannot be reached, run `hermetic fail --reason …` and message the `hermetic` session; never retry indefinitely.

### 6.4 Task session settings

`.hermetic/tasks/<task>/claude-settings.json`, generated by Hermetic and passed with `--settings`:

| Setting | Value |
|---|---|
| Sandbox | Enabled; the session fails if the sandbox is unavailable; sandboxed commands run without prompts; running commands outside the sandbox on request is disabled. |
| Commands outside the sandbox | `hermetic run` and `hermetic fail`, allowed without prompts. |
| Network | The domains listed in `.hermetic.yml`. |
| File edits | Allowed in the workspace without prompts; denied for `.claude/`, `.tasks/`, `.docs/`, the docs folder, every other task, and the task's own `meta.yml`, `code/`, `artifacts/`, `run.log` and settings file. |
| File reads | Allowed for `.hermetic/tasks/` and `.hermetic/docs/` (needed to read through the links). |
| Permission mode | Accept edits. |

### 6.5 Coordinator instructions

`.hermetic/COORDINATOR.md` tells the coordinator session: what Hermetic is; the commands of section 6.1; to create tasks with the researcher and write their briefs; when a task session reports, to check `hermetic status`, help the researcher review, and run `accept` or `reject` only on the researcher's decision; to message the task session with the outcome; never to do research itself.

### 6.6 Configuration (`.hermetic.yml`)

| Key | Meaning |
|---|---|
| `model` | Model for task sessions, default `claude-opus-5-5`. |
| `allowed_domains` | Domains task sessions may reach, default `pypi.org`, `files.pythonhosted.org`, `github.com`. The researcher adds data sources (for example the ClickHouse host). |

## 7. Status

Design phase. Next: `docs/REQUIREMENTS.md`, `docs/DESIGN.md`, then implementation.

Verified by experiment (Claude Code 2.1.287, macOS):

- Claude Code's sandbox blocks writes outside the workspace for shell commands and their child processes, including through symbolic links and `chmod`, and deny rules block Claude's own edit tools outside it.
- `hermetic run` can run outside the sandbox without prompts while commands combined with it are forced back into the sandbox.
- Settings passed with `--settings` cannot be changed by the agent; settings inside the workspace would be partly ignored.

Still to verify interactively: a sandboxed task session's message reaches the coordinator without a prompt.

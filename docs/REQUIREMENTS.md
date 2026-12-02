# Hermetic requirements

This document lists the requirements Hermetic must satisfy. It is derived from `docs/README.md` (frozen), which explains the reasoning and defines every term, path and command used here. Where this document and the README disagree, the README wins and this document must be corrected.

Each requirement has an identifier for reference in the design, the code and the tests. "Must" marks a requirement; "should" marks a preference that may be dropped with a reason recorded in `docs/DESIGN.md`.

## 1. Scope and assumptions

| ID | Assumption |
|---|---|
| A-1 | One researcher uses Hermetic on one macOS machine with Docker Desktop. |
| A-2 | The host has Docker and git installed. Everything else needed inside containers is in the image. |
| A-3 | The image is built manually from the Dockerfile in this repository and tagged locally before Hermetic is used. |
| A-4 | The researcher creates a Claude Code token once with `claude setup-token` and stores it in `.hermetic.secrets.env`. |
| A-5 | Containers have unrestricted network access. What runs read from the network is not recorded (README 4.9, known gap). |
| A-6 | The researcher manages agent sessions from the Claude app through Remote Control. |

## 2. Functional requirements

### 2.1 Project setup

| ID | Requirement |
|---|---|
| FR-INIT-1 | `hermetic init` must create `.hermetic.yml` and `.hermetic.secrets.env` from templates in the current directory, without overwriting existing files. |
| FR-INIT-2 | `hermetic init` must create `.hermetic/`, `.hermetic/history/tasks/`, `.hermetic/tasks/` and an empty host mirror `.hermetic/mirror.git`. |
| FR-INIT-3 | `hermetic init` must add `.hermetic/` and `.hermetic.secrets.env` to `.gitignore` in the current directory, creating it if necessary, without duplicating entries. |
| FR-INIT-4 | Every other command must fail with a clear message if it is not run in a directory containing `.hermetic.yml` and `.hermetic/`. |
| FR-CONF-1 | `.hermetic.yml` must support the keys `image` (required), `run.cpus` and `run.memory` (optional). Unknown keys must be rejected with an error. |
| FR-CONF-2 | Secrets must be read only from `.hermetic.secrets.env`, never from `.hermetic.yml`. |

### 2.2 Tasks

| ID | Requirement |
|---|---|
| FR-TASK-1 | `hermetic task create <task>` must reject names that do not follow the naming rule (README 4.1) and names of existing tasks. |
| FR-TASK-2 | `hermetic task create` must create `.hermetic/tasks/<task>/` with `workspace/`, `claude/`, `submissions/` and `runs/{waiting,accepted,rejected}/`. |
| FR-TASK-3 | `hermetic task create` must initialise `workspace/` as a git repository containing the workspace template (README 6.6) as its first commit, with a git identity configured in the repository. |
| FR-TASK-4 | `hermetic task create` must generate the template's `uv.lock` with the uv in the image, so that the template passes `hermetic-agent test` unchanged. |
| FR-TASK-5 | `hermetic task create` must write `claude/CLAUDE.md` from the template (README 6.6). |
| FR-TASK-6 | `hermetic task rm <task>` must remove the agent container, `.hermetic/tasks/<task>/` and the mirror refs `refs/hermetic/<task>/*`, and must not touch `.hermetic/history/`. |
| FR-TASK-7 | `hermetic task rm` must refuse while a run of the task is in progress, unless `--force` is given, in which case it must stop and remove the run container first. |
| FR-TASK-8 | `hermetic task ps` must list tasks whose agent container is running with their number of waiting submissions; `-a` must list all tasks. |

### 2.3 Agent container

| ID | Requirement |
|---|---|
| FR-CONT-1 | `hermetic container up <task>` must fail with a message telling the researcher to build the image if the configured image does not exist locally. It must never build or pull an image. |
| FR-CONT-2 | `hermetic container up` must start the container detached, named and labelled as in README 6.3, running as the non-root user, with exactly the volumes of README 6.3 in the stated modes. |
| FR-CONT-3 | `hermetic container up` must pass the environment variables of README 6.4, including the Claude token from `.hermetic.secrets.env`. |
| FR-CONT-4 | `hermetic container up` must start Claude Code in tmux session `hermetic` without permission prompts and with Remote Control enabled. |
| FR-CONT-5 | The container must stay running if Claude Code exits; the tmux pane must then fall back to a shell. |
| FR-CONT-6 | `hermetic container up` must do nothing, successfully, if the task's container is already running. |
| FR-CONT-7 | `hermetic container down <task>` must stop and remove the agent container and must not change any task state on disk. |

### 2.4 Agent commands

| ID | Requirement |
|---|---|
| FR-AGENT-1 | `hermetic-agent test` and `hermetic-agent submit` must perform the submission checks listed in README 6.2 on `HEAD` and stop with a non-zero exit code and a readable report if any check fails. |
| FR-AGENT-2 | `hermetic-agent test` must export `HEAD` into a fresh temporary directory, install the locked dependencies into a fresh environment, and run `main.py` there with a fresh temporary `HERMETIC_OUT_DIR`. |
| FR-AGENT-3 | `hermetic-agent test` must report the exit code of `main.py`, declared outputs that are missing, and files produced but not declared; it must exit non-zero if the exit code is not 0 or a declared output is missing. |
| FR-AGENT-4 | `hermetic-agent test` must use the same success rule as a host run (README 4.6). |
| FR-AGENT-5 | `hermetic-agent submit` must determine the next version as one more than the highest version found in `/hermetic/submissions/` and `/hermetic/runs/`, or `v1` if there is none. |
| FR-AGENT-6 | `hermetic-agent submit` must write a git bundle of `HEAD` with no prerequisites to a temporary file in `/hermetic/submissions/` and then rename it to `v<N>.bundle`, so that the host never sees a partial file. |
| FR-AGENT-7 | `hermetic-agent submit` must return immediately after writing the bundle, printing the version and a message that the researcher will run and review it. |
| FR-AGENT-8 | Both commands must require no arguments and no knowledge of Hermetic's internals from the agent. |

### 2.5 Ingest

| ID | Requirement |
|---|---|
| FR-ING-1 | Every `hermetic` command except `init` must ingest new submissions from all tasks' drop directories before doing anything else. |
| FR-ING-2 | Ingest must consider only regular files named `v<N>.bundle` and ignore everything else, including symlinks and temporary files. |
| FR-ING-3 | Ingest must verify that the bundle has no prerequisites and exactly one head, and that version `v<N>` does not already exist for the task. |
| FR-ING-4 | Ingest must fetch a valid bundle into the host mirror under `refs/hermetic/<task>/v<N>` with object checking enabled. |
| FR-ING-5 | Ingest must create `runs/waiting/v<N>/` containing the bundle and a `status.yml` with run status `not_run`, and must remove the file from the drop directory. |
| FR-ING-6 | Ingest must move an invalid file to `runs/rejected/invalid_<timestamp>_v<N>/` with a `reason.txt` explaining the failure. |
| FR-ING-7 | Ingest must never run git inside a task's workspace. |

### 2.6 Runs

| ID | Requirement |
|---|---|
| FR-RUN-1 | `hermetic sub run <task> <version>` must be accepted only for a waiting submission with run status `not_run`. |
| FR-RUN-2 | Before running, the host must repeat the submission checks on the archived code and reject the submission (as a failed run) if they fail. |
| FR-RUN-3 | The host must archive the commit from the host mirror into `runs/waiting/v<N>/code/`. |
| FR-RUN-4 | The host must start a detached run container, named and labelled as in README 6.3, with exactly the volumes of README 6.3: the code read-only, each declared input read-only at its history path, and the output directory read-write. |
| FR-RUN-5 | The run container must install the locked dependencies with `uv sync --locked --no-install-project` into an environment outside `/workspace`, then run `main.py` with `/workspace` as the working directory. |
| FR-RUN-6 | The host must apply `run.cpus` and `run.memory` when configured. |
| FR-RUN-7 | `sub run` must set the run status to `running`, wait for the container, and finish the run. Interrupting `sub run` must not stop the container. |
| FR-RUN-8 | Every `hermetic` command must finish every exited run container using the procedure in README 4.6. |
| FR-RUN-9 | A run must succeed if and only if `main.py` exits with 0 and every declared output exists as defined in README 4.6. |
| FR-RUN-10 | When finishing a run, the host must delete undeclared files, symlinks and special files from the output directory without following links. |
| FR-RUN-11 | A successful run must set the run status to `succeeded`. A failed run must delete the outputs, move the submission to `runs/rejected/` with reason `run failed` and the cause, and send the session pointer. |
| FR-RUN-12 | `hermetic sub logs <task> <version>` must print the run logs; `-f` must follow a running container. |

### 2.7 Review and history

| ID | Requirement |
|---|---|
| FR-REV-1 | `hermetic sub accept <task> <version>` must be accepted only for a waiting submission with run status `succeeded`. |
| FR-REV-2 | `sub accept` must write `history/tasks/<task>/submissions/v<N>/` and `history/tasks/<task>/artifacts/v<N>/` as described in README 6.1, each through a temporary directory renamed into place. |
| FR-REV-3 | `sub accept` must make everything it writes to the history read-only on the host. |
| FR-REV-4 | `sub accept` must move the submission to `runs/accepted/v<N>/`, set `decided`, and send the session pointer. |
| FR-REV-5 | `hermetic sub reject <task> <version> --reason <text>` must require a reason and be accepted only for a waiting submission that is not running. |
| FR-REV-6 | `sub reject` must delete the outputs, record the reason and `decided` in `status.yml`, move the submission to `runs/rejected/v<N>/`, and send the session pointer. |
| FR-REV-7 | Accepted and rejected submissions must never change state again. |
| FR-REV-8 | Hermetic must never modify or delete anything under `history/tasks/` after writing it, except through `task rm`, which must not touch it either. |
| FR-REV-9 | `hermetic sub ps` must list waiting submissions of all tasks with the columns of README 6.1; `-a` must include accepted and rejected ones. |
| FR-REV-10 | `hermetic sub inspect <task> <version>` must show status, manifest, outputs and provenance. |

### 2.8 Notification

| ID | Requirement |
|---|---|
| FR-NOT-1 | On a failed run, acceptance and rejection, the host must send the corresponding one-line pointer of README 4.5 to the task's tmux session. |
| FR-NOT-2 | The pointer must be sent as literal text followed by a separate Enter, and only if the agent container is running and the pane's current command is not a shell. |
| FR-NOT-3 | If the pointer cannot be sent, the command must still succeed and must say that the agent was not notified. |
| FR-NOT-4 | `--quiet` must suppress the pointer. |

### 2.9 Provenance

| ID | Requirement |
|---|---|
| FR-PROV-1 | Every finished run must have a `record.yml` with all items listed in README 4.9. |
| FR-PROV-2 | Input hashes must be computed from the files actually mounted into the run, at run start. |
| FR-PROV-3 | Output hashes must be computed after the output directory has been cleaned. |
| FR-PROV-4 | An accepted submission's `provenance.yml` must be identical to its run's `record.yml`. |

## 3. Integrity and security requirements

| ID | Requirement |
|---|---|
| SR-1 | The agent must never receive the Docker socket, the host mirror, other tasks' workspaces, or write access to the history. |
| SR-2 | All mounts must match README 6.3 exactly; any mount listed as read-only must be mounted read-only. |
| SR-3 | The host must validate every task name, version, manifest path and file name before using it in a path or command, and must refuse `..`, absolute paths and names outside the naming rule. |
| SR-4 | The host must never follow symlinks when copying, hashing, cleaning or publishing files produced by the agent or a run. |
| SR-5 | The host must never execute git commands inside a task's workspace or with a task's workspace configuration. |
| SR-6 | Run containers must not share any writable state with other containers except their own output directory. |
| SR-7 | Containers must run as a non-root user. |
| SR-8 | Ingest, finishing runs and every state change must hold an exclusive lock on `.hermetic/lock`; waiting for a container must not hold it. |
| SR-9 | Every state change on disk must be crash-safe: an interrupted command must leave each submission in exactly one of `waiting/`, `accepted/` or `rejected/`, and a repeated command must complete or report the interrupted operation. |

## 4. Non-functional requirements

| ID | Requirement |
|---|---|
| NFR-1 | Hermetic must have no long-running processes on the host. |
| NFR-2 | Hermetic's host dependencies must be limited to Docker and git, plus the runtime of the language it is implemented in. |
| NFR-3 | All state must live in `.hermetic.yml`, `.hermetic.secrets.env` and `.hermetic/`; copying them must move the whole setup. |
| NFR-4 | State files must be human-readable (YAML or plain text) so that the researcher and the agent can inspect them with ordinary tools. |
| NFR-5 | Error messages must say what went wrong and what to do next. |
| NFR-6 | The code should be organised in small modules with clear boundaries (ingest, runs, review, containers, notification, agent commands), communicating through the files defined in the README. |
| NFR-7 | Every functional requirement should be covered by an automated test; tests that need Docker may be marked and run separately. |

## 5. Out of scope

Everything listed as a non-goal in README section 3, and:

- Re-running accepted submissions and comparing results.
- Pulling images from a registry.
- Network control or recording of network access.
- Run timeouts.
- Any database integration.

## 6. Acceptance scenarios

Each scenario must pass end to end on the researcher's machine.

| ID | Scenario | Expected result |
|---|---|---|
| AS-1 | `hermetic init` in an empty directory, then fill in the token. | Configuration files, layout and `.gitignore` exist; running `init` again changes nothing. |
| AS-2 | `hermetic task create demo`, then `container up demo`. | The container runs with the correct mounts and user; Claude Code is running in tmux and reachable through Remote Control. |
| AS-3 | Inside the container, run `hermetic-agent test` on the unmodified template. | The test passes. |
| AS-4 | Inside the container, run `hermetic-agent submit`. Then on the host, `hermetic sub ps`. | `v1` is listed as waiting with run status `not_run`; the drop directory is empty. |
| AS-5 | `hermetic sub run demo v1`, then `sub accept demo v1`. | Code, provenance, logs and artifacts appear read-only under `history/tasks/demo/`; `v1` is in `runs/accepted/`; the agent receives the pointer. |
| AS-6 | Submit code whose `main.py` exits with 1, then `sub run`. | The submission is in `runs/rejected/` with reason `run failed`, logs are kept, outputs are deleted, the agent receives the pointer. |
| AS-7 | Submit code that does not produce a declared output, then `sub run`. | Same as AS-6, with the missing output named in the reason. |
| AS-8 | Submit, run successfully, then `sub reject demo v<N> --reason "..."`. | The submission is in `runs/rejected/` with the reason; outputs are deleted; nothing is written to the history. |
| AS-9 | A second task declares an input from `tasks/demo/artifacts/v1/` and an undeclared one from the history; it is run. | The declared input is readable in the run; the undeclared one is absent; provenance lists the declared input's hashes. |
| AS-10 | A run's `main.py` creates a symlink to a host file in the output directory and declares it as output. | The run fails; nothing outside the output directory is read or copied. |
| AS-11 | Start `sub run` on a long run and press Ctrl-C; later run `hermetic sub ps` after the container has exited. | The run continued; `sub ps` finishes it and shows its final state. |
| AS-12 | `container down demo`, then `container up demo`. | No task state is lost; a new Claude session starts on the same workspace. |
| AS-13 | Place a file named `v99.bundle` with garbage content in a drop directory, then run any command. | It is moved to `runs/rejected/invalid_…` with a reason; other submissions are unaffected. |
| AS-14 | After submitting, rewrite the workspace history and delete the commit; then `sub run`. | The run uses the commit from the host mirror and succeeds. |
| AS-15 | `task rm demo` while a run is in progress, then with `--force`. | Refused without `--force`; with it, the run container and task directories are removed and `history/tasks/demo/` is intact. |

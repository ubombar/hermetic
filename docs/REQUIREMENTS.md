# Hermetic requirements

Derived from `docs/README.md`, which defines every term, path and command used here. Where the two disagree, the README wins. Each requirement has an identifier for reference in the design, the code and the tests.

## 1. Assumptions

| ID | Assumption |
|---|---|
| A-1 | One researcher on one macOS machine with Claude Code installed and logged in, `uv` and `git` installed. |
| A-2 | `hermetic` is installed once with `uv tool install` and is on `PATH` for every session. |
| A-3 | The researcher starts the coordinator session and task sessions in terminals; sessions end when their terminal does. |

## 2. Functional requirements

### 2.1 Project

| ID | Requirement |
|---|---|
| FR-INIT-1 | `hermetic init` creates `.hermetic.yml`, `.hermetic/docs/`, `.hermetic/tasks/` and `.hermetic/COORDINATOR.md` in the current directory, never overwriting existing files. |
| FR-INIT-2 | `hermetic init` adds the line `@.hermetic/COORDINATOR.md` to `CLAUDE.md` in the current directory, creating the file if needed, without duplicating the line. |
| FR-INIT-3 | Every other command finds the project by looking for `.hermetic.yml` and `.hermetic/` in the current directory and its parents, and fails clearly if there is none. |
| FR-CONF-1 | `.hermetic.yml` supports `model` (default `claude-opus-5-5`) and `allowed_domains` (default `pypi.org`, `files.pythonhosted.org`, `github.com`). Unknown keys are an error. |

### 2.2 Tasks

| ID | Requirement |
|---|---|
| FR-NEW-1 | `hermetic new <task>` rejects names outside the naming rule and existing tasks. |
| FR-NEW-2 | It creates the workspace from the template (README 6.3), runs `uv lock` and `git init` in it, and commits everything as the initial commit. |
| FR-NEW-3 | It writes `CLAUDE.md` with the brief from `--brief` (or a placeholder) followed by the fixed rules. |
| FR-NEW-4 | It writes `meta.yml` with status `working` and the creation time, and the task's settings file (README 6.4). |
| FR-NEW-5 | It refreshes links and settings of all non-frozen tasks (FR-LINK-1). |
| FR-START-1 | `hermetic start <task>` refuses final tasks, then replaces itself with `claude --settings <settings file> --remote-control <task> --model <model>` in the workspace, with `HERMETIC_TASK=<task>` and `HERMETIC_ROOT=<project root>` in the environment. |
| FR-STATUS-1 | `hermetic status` lists every task with status, shared flag and time of the latest run. `hermetic status <task>` shows its `meta.yml` readably. |

### 2.3 Runs

| ID | Requirement |
|---|---|
| FR-RUN-1 | `hermetic run` refuses tasks that are not `working` or `ready`. |
| FR-RUN-2 | It checks that `main.py`, `manifest.yml`, `pyproject.toml`, `uv.lock` and `.python-version` exist in the workspace and that the manifest is valid (README 4.7). |
| FR-RUN-3 | Every declared input must be a path under `.docs/` or under `.tasks/<other>/` where `<other>` is an accepted, shared task, and must exist at its source in `.hermetic/`. Inputs are resolved from `.hermetic/`, never from the workspace's own `.tasks/` or `.docs` entries. |
| FR-RUN-4 | It snapshots the workspace into a fresh `code/`, excluding `.git`, `.venv`, `out`, `.tasks`, `.docs`, `.claude`, `__pycache__` and `CLAUDE.md`, without following symbolic links, and records the hash of every file. |
| FR-RUN-5 | It builds a fresh temporary run directory from the snapshot, links each declared input into it at its declared path, and nothing else. |
| FR-RUN-6 | It runs `uv sync --locked --no-install-project` with the environment inside the run directory, then runs `main.py` with that environment's Python, in the run directory, with `HERMETIC_OUT_DIR` set to an empty output directory. Output is shown on the terminal and saved to `run.log`. |
| FR-RUN-7 | The run succeeds if and only if `main.py` exits with 0 and every declared output exists as a regular file, or as a directory containing only regular files and directories. |
| FR-RUN-8 | On success, the declared outputs are copied, without following links, into a fresh `artifacts/`, and the status becomes `ready`. On failure, `artifacts/` is emptied and the status becomes `working`. |
| FR-RUN-9 | `meta.yml` receives the provenance of README 4.8 and the manifest's description and methodology. |
| FR-RUN-10 | The temporary run directory is deleted afterwards. |

### 2.4 Decisions and sharing

| ID | Requirement |
|---|---|
| FR-FAIL-1 | `hermetic fail --reason <text>` sets a `working` or `ready` task to `failed`, records the reason and time, and freezes it. |
| FR-ACC-1 | `hermetic accept <task>` sets a `ready` task to `accepted` with `shared: true`, records the time, freezes it and refreshes links. |
| FR-REJ-1 | `hermetic reject <task> --reason <text>` sets a `ready` task to `rejected`, records the reason and time, and freezes it. |
| FR-SHARE-1 | `hermetic unshare <task>` and `hermetic share <task>` apply only to accepted tasks, set `shared`, and refresh links. |
| FR-FREEZE-1 | Freezing makes every file and directory of the task read-only. Hermetic itself may lift and restore this only to update `meta.yml` (`share`, `unshare`). |
| FR-LINK-1 | Refreshing links makes every non-frozen workspace contain `.docs` pointing to `.hermetic/docs/` and `.tasks/<t>` pointing to `.hermetic/tasks/<t>/` for exactly the accepted, shared tasks, and regenerates every non-frozen task's settings file. |

### 2.5 Agent use

| ID | Requirement |
|---|---|
| FR-AG-1 | When `HERMETIC_TASK` is set, every command uses that task and the project given by `HERMETIC_ROOT` (both set by `hermetic start`), never the working directory; a different task named in the arguments is an error. When it is not set, commands that act on a task require its name. |
| FR-AG-2 | When `HERMETIC_TASK` is set, `accept`, `reject`, `share`, `unshare`, `new` and `init` refuse to run. |
| FR-AG-3 | The settings file implements README 6.4: sandbox enabled and required, commands outside the sandbox only for `hermetic run` and `hermetic fail`, network limited to `allowed_domains`, edits denied outside the workspace and for `.claude/`, `.tasks/`, `.docs/`, reads allowed for `.hermetic/tasks/` and `.hermetic/docs/`. |

## 3. Integrity requirements

| ID | Requirement |
|---|---|
| SR-1 | Hermetic validates every task name and manifest path before use and refuses `..`, absolute paths and names outside the naming rule. |
| SR-2 | Hermetic never follows symbolic links when copying or hashing workspace or run output files. |
| SR-3 | Hermetic never runs `git` inside a workspace after `hermetic new`; it reads the commit from `.git` files directly. |
| SR-4 | State-changing commands hold an exclusive lock on `.hermetic/lock`. |
| SR-5 | `meta.yml` is written atomically. |

## 4. Non-functional requirements

| ID | Requirement |
|---|---|
| NFR-1 | Python 3.13 or newer; the only runtime dependency is PyYAML. |
| NFR-2 | Small modules with clear responsibilities; every requirement covered by an automated test. |
| NFR-3 | Error messages say what went wrong and what to do. |

## 5. Acceptance scenarios

| ID | Scenario | Expected |
|---|---|---|
| AS-1 | `hermetic init`, then `hermetic new demo`, then `hermetic run demo` on the template. | The run succeeds; `artifacts/`, `code/`, `run.log` exist; status `ready`. |
| AS-2 | `hermetic accept demo`, then `hermetic new second`. | `demo` is frozen; `second`'s workspace has `.tasks/demo` and `.docs`. |
| AS-3 | In `second`, declare an input from `.tasks/demo/artifacts/` and one undeclared file, and run. | The declared input is readable in the run; the undeclared path does not exist; provenance lists the declared input's hashes. |
| AS-4 | `hermetic unshare demo`, then `hermetic share demo`. | The link disappears from `second`, then reappears; `meta.yml` records `shared`. |
| AS-5 | A `main.py` that exits with 1, or misses a declared output. | Status stays `working`; `artifacts/` is empty; `run.log` shows the cause. |
| AS-6 | `hermetic fail --reason x` and `hermetic reject … --reason y`. | Final statuses with reasons; tasks frozen; `run`, `start` refused afterwards. |
| AS-7 | `hermetic start second` and, in the session, ask the agent to write outside the workspace and through `.tasks/demo`. | Both writes fail. |
| AS-8 | In the task session, `hermetic run` and `hermetic accept second`. | `run` works without a prompt; `accept` is refused. |
| AS-9 | The task session messages the coordinator session `hermetic`. | The message arrives. |

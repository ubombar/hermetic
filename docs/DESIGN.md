# Hermetic implementation design

This document describes how Hermetic is implemented. It is written for the coding agents that will build it. Read `docs/README.md` (what and why, frozen) and `docs/REQUIREMENTS.md` (what must hold, approved) first; this document only decides *how*. Requirement identifiers (FR-, SR-, NFR-, AS-) refer to `docs/REQUIREMENTS.md`.

Where this document is silent, choose the simplest implementation that satisfies the requirements and record the choice in section 12.

## 1. Technology choices

| Concern | Choice | Reason |
|---|---|---|
| Language | Python 3.13 or newer | Same language as the research code; good standard library for files, subprocesses, hashing and tar extraction. |
| Packaging | One uv project, one package `hermetic`, two console scripts: `hermetic` and `hermetic-agent` | Shared code (names, manifest, checks, success rule) is written once. |
| Host installation | `uv tool install --editable .` from this repository | No extra host dependencies beyond uv, Docker and git (NFR-2). |
| Image installation | The Dockerfile copies the repository and runs `uv tool install .` | `hermetic-agent` is on the agent's `PATH`. |
| Command-line parsing | `argparse` (standard library) | No dependency; the command set is small. |
| YAML | PyYAML (`yaml.safe_load`, `yaml.safe_dump`) | The only runtime dependency. |
| Docker | The `docker` command-line tool through `subprocess` | Uses the existing tool directly; no Docker SDK. |
| git | The `git` command-line tool through `subprocess` | Same reason. |
| Locking | `fcntl.flock` on `.hermetic/lock` | Standard library, released automatically if the process dies. |
| Tests | pytest; tests needing Docker are marked `docker` | NFR-7. |

## 2. Repository layout

| Path | Contents |
|---|---|
| `pyproject.toml`, `uv.lock` | The `hermetic` package. Dependencies: `pyyaml`. Development dependency: `pytest`. Scripts: `hermetic = "hermetic.cli:main"`, `hermetic-agent = "hermetic.agent_cli:main"`. |
| `docker/Dockerfile` | The agent and run image (section 9). |
| `docker/entrypoint.sh` | Agent container entry point (section 9). |
| `src/hermetic/` | The package; modules in section 3. |
| `src/hermetic/templates/` | Files written by `init` and `task create` (README 6.6). |
| `tests/unit/` | Tests without Docker. |
| `tests/docker/` | Tests that need Docker and the built image, including the acceptance scenarios. |
| `docs/` | README, REQUIREMENTS, DESIGN, archive. |

## 3. Modules

Modules are small and talk to each other through the functions listed here and through the files defined in the README (NFR-6). Only `cli.py` and `agent_cli.py` print to the terminal or read arguments; all other modules raise `HermeticError` on failure and return values otherwise.

| Module | Responsibility | Used by |
|---|---|---|
| `errors.py` | `HermeticError(message, hint=None)`; the CLIs print `error: <message>` and `hint: <hint>` to stderr and exit 1. Usage errors exit 2. | all |
| `names.py` | Validation of task names, versions (`v<N>`) and relative paths (no `..`, no leading `/`, no empty parts). Parsing and formatting of versions. | all |
| `paths.py` | `Project` class: locates the project root (current directory containing `.hermetic.yml` and `.hermetic/`), and builds every path in README 6.5. No other module concatenates paths under `.hermetic/` itself. | all host modules |
| `config.py` | Loads and validates `.hermetic.yml` (FR-CONF-1) and `.hermetic.secrets.env` (FR-CONF-2). | host modules |
| `fsutil.py` | Atomic file write (write to temp file in the same directory, `fsync`, `os.replace`); copying trees without following symlinks; deleting trees; making trees read-only; walking trees with `os.walk(followlinks=False)` and `lstat`; SHA-256 of files. | all |
| `lock.py` | `project_lock(project)` context manager around `flock` (SR-8). | host modules |
| `manifest.py` | Parses and validates `manifest.yml` into a `Manifest` dataclass (`description`, `methodology`, `inputs`, `outputs`). | checks, runs, review, agent |
| `checks.py` | The submission checks of README 6.2, run against a directory containing the files of a commit plus the history root. Returns a list of problems. | agent, runs |
| `outputs.py` | The success rule and output cleaning (README 4.6): `evaluate(out_dir, manifest) -> OutputReport` (missing, undeclared, invalid entries) and `clean(out_dir, manifest)`. | agent, runs |
| `gitops.py` | All git calls, with the safe environment of section 6. Bundle header parsing, fetch into the mirror, tree export, tree listing. | ingest, runs, agent |
| `docker.py` | Thin wrappers: `image_exists`, `run_detached`, `run_foreground`, `inspect`, `wait`, `logs`, `stop`, `rm`, `exec`, `ps_by_label`. | containers, runs, tasks, notify |
| `state.py` | Reading and writing `status.yml`; locating a submission (`waiting`, `accepted`, `rejected`); moving a submission between state directories; listing submissions. | ingest, runs, review, cli |
| `ingest.py` | The ingest procedure (README 4.7, FR-ING-*). | cli |
| `runs.py` | Starting a run and finishing exited runs (README 4.6, FR-RUN-*). | cli |
| `review.py` | Accept and reject (FR-REV-*), and recovery of interrupted operations (SR-9). | cli |
| `provenance.py` | Building `record.yml`: input and output hashes, environment, timing. | runs |
| `notify.py` | Sending the session pointer (README 4.5, FR-NOT-*). | runs, review |
| `tasks.py` | `init`, `task create`, `task rm`, `task ps`. | cli |
| `containers.py` | `container up`, `container down`. | cli |
| `runner.py` | Code executed inside a run container and by `hermetic-agent test`: install dependencies, report versions, run `main.py`. | agent_cli, run containers |
| `display.py` | `safe(text)`: replaces non-printable characters with `?` in agent-derived text before it is printed (terminal escape injection). | cli, agent_cli |
| `cli.py` | Host command-line interface. Every command except `init` runs the preamble of section 4.1. | user |
| `agent.py` | `hermetic-agent submit` logic: checks on `HEAD` (exported with `gitops.export_tree`), next version, writing the bundle. Container locations come from `AgentPaths` (overridable for tests). | agent_cli |
| `agent_cli.py` | `hermetic-agent test`, `hermetic-agent submit`, and the internal commands `_run` and `_bootstrap`. | agent, containers |

Internal commands start with `_`, are not listed in help output, and are not part of the agent's interface.

## 4. Host command flow

### 4.1 Preamble

Every host command except `init` does, in order:

1. Locate the project (`paths.Project.find()`), load the configuration.
2. Acquire the project lock.
3. Run recovery (section 7.4).
4. Run ingest (section 5).
5. Finish every exited run container (section 7.2).
6. Release the lock, unless the command itself changes state, in which case it keeps the lock until its state change is done.

### 4.2 Command summary

| Command | Module | Holds the lock | Notes |
|---|---|---|---|
| `init` | `tasks.init_project` | no (no project yet) | Never overwrites existing files (FR-INIT-1). Appends missing lines to `.gitignore` (FR-INIT-3). |
| `task create` | `tasks.create` | yes | Section 8.1. |
| `task rm` | `tasks.remove` | yes | Checks for a run container labelled with the task; with `--force` stops and removes it, then removes the agent container, `.hermetic/tasks/<task>/` and the mirror refs (`git update-ref -d` for each `refs/hermetic/<task>/*`). |
| `task ps` | `tasks.list` | preamble only | Running state from `docker.ps_by_label(role=agent)`. |
| `container up` | `containers.up` | preamble only | Section 8.2. |
| `container down` | `containers.down` | preamble only | `docker stop` then `docker rm`; absent container is not an error. |
| `sub ps` | `cli` + `state.list_all` | preamble only | Columns from README 6.1; description is the first line of the manifest's `description`, truncated to 60 characters. |
| `sub run` | `runs.start`, then `runs.wait_and_finish` | while starting and finishing, not while waiting | Section 7.1. |
| `sub logs` | `runs.logs` | preamble only | Running: `docker logs [-f] <container>`. Finished: print `logs/run.log`; `-f` on a finished submission just prints. |
| `sub inspect` | `cli` | preamble only | Prints `status.yml`, the manifest, the output list with sizes, and `record.yml` if present. |
| `sub accept` | `review.accept` | yes | Section 7.3. |
| `sub reject` | `review.reject` | yes | Section 7.3. |

Every command that addresses a submission takes `<task> <version>`, validates both with `names.py`, and fails with a clear message if the task or submission does not exist or is in the wrong state.

## 5. Ingest

`ingest.run(project)` iterates over tasks in name order and, for each task, over drop-directory entries in version order.

1. Skip entries that are not regular files (`lstat`) or whose name does not match `^v([1-9][0-9]*)\.bundle$`.
2. If `state.find(task, version)` finds the version in any state directory, reject the file as `duplicate version`.
3. Parse the bundle header with `gitops.read_bundle_header(path)` (section 6.2). Reject if the header is malformed, has prerequisites, or does not have exactly one head.
4. `gitops.fetch_bundle(mirror, path, head_sha, ref)` with `ref = refs/hermetic/<task>/v<N>`. Reject if git fails or if the fetched object is not a commit.
5. Create `runs/waiting/v<N>.tmp/`, move the bundle into it as `bundle`, write `status.yml` (`run_status: not_run`), then rename the directory to `runs/waiting/v<N>/`.

Rejecting a file means: create `runs/rejected/invalid_<YYYYMMDDTHHMMSSZ>_v<N>/`, move the file into it, and write `reason.txt` with one line. A failure in one file never stops ingest of the others.

Ingest never reads the task's workspace (FR-ING-7).

## 6. Git usage

### 6.1 Safe environment

Every git call made by the host goes through `gitops._git(args, cwd=None)`, which:

- sets `GIT_CONFIG_NOSYSTEM=1`, `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_TERMINAL_PROMPT=0`, `GIT_ATTR_NOSYSTEM=1`;
- passes `-c core.hooksPath=/dev/null -c core.fsmonitor=false -c protocol.file.allow=always -c transfer.fsckObjects=true`;
- only ever uses the mirror (`--git-dir=.hermetic/mirror.git`) as its repository;
- never receives a task workspace path as `cwd` or `--git-dir` (SR-5).

The mirror is created by `init` with `git init --bare`.

### 6.2 Bundle header

`read_bundle_header(path)` reads at most 1 MiB from the start of the file and parses the git bundle format directly, without git: the first line must be `# v2 git bundle` or `# v3 git bundle`; for v3, capability lines starting with `@` follow; then prerequisite lines starting with `-` and reference lines `<40-hex-sha> <refname>`; the header ends at the first empty line. It returns the prerequisites and the list of heads. Any deviation is a malformed bundle.

### 6.3 Fetching and exporting

| Operation | Command |
|---|---|
| Fetch a submission | `git --git-dir=<mirror> fetch <bundle-path> <head-sha>:refs/hermetic/<task>/v<N>` (with the safe environment), then `git cat-file -t <sha>` must print `commit`. |
| Tree listing for provenance | `git ls-tree -r -l --full-tree <sha>` |
| Export a tree into a directory | `git ls-tree -r -z --full-tree <sha>` to list entries, then `git cat-file --batch` to read blobs; write regular files with mode `0644` or `0755`, recreate symlinks as symlinks (never followed), refuse submodules (mode `160000`). |

The export does not use `git archive` or `git checkout`, so attributes, filters and line-ending conversion in the submitted tree cannot alter the exported files. The same export function is used by `hermetic-agent test` on the agent's own repository.

### 6.4 Agent side

`hermetic-agent` runs git only inside the agent container, on `/workspace`, which is the agent's own repository:

| Operation | Command |
|---|---|
| Uncommitted changes | `git status --porcelain` must print nothing. |
| `HEAD` commit | `git rev-parse HEAD` |
| Bundle | `git bundle create <tmp> HEAD` (a full bundle of `HEAD`'s history; no prerequisites). |

## 7. Submissions

### 7.1 Starting a run (`runs.start`)

Under the lock:

1. Locate the submission; require state `waiting` and `run_status: not_run` (FR-RUN-1).
2. Export the commit from the mirror into `runs/waiting/v<N>/code/` (section 6.3).
3. Run `checks.run(code_dir, history_root)`. If it reports problems, finish the submission as failed with reason `run failed: submission checks failed` and the problems listed, and stop (FR-RUN-2).
4. Hash the declared inputs from their host paths (`provenance.hash_inputs`, FR-PROV-2) and keep the result for the record.
5. Create an empty `out/`.
6. Start the run container (section 7.5) and record `run_status: running` and `started` in `status.yml`.

Then release the lock, call `docker wait <container>` and, when it returns, reacquire the lock and finish the run (section 7.2). On `KeyboardInterrupt` while waiting, print that the run continues and that any later command will record its result, and exit 130 (FR-RUN-7).

### 7.2 Finishing runs (`runs.finish_exited`)

Find run containers with `docker ps -a --filter label=hermetic.role=run` whose status is `exited` or `dead`, and finish each one:

1. Read `State.ExitCode`, `State.StartedAt` and `State.FinishedAt` with `docker inspect`.
2. Write `docker logs <container>` (stdout and stderr, in order) to `logs/run.log`.
3. Extract the environment report line from the log (section 7.5).
4. `outputs.clean(out, manifest)`, then `outputs.evaluate(out, manifest)`.
5. Success if the exit code is 0 and no declared output is missing or invalid (FR-RUN-9).
6. Hash the outputs and write `record.yml` (section 10.3).
7. On success, set `run_status: succeeded`. On failure, set `run_status: failed`, delete `out/`, set `reason` to `run failed: exit code <c>` or `run failed: missing outputs: <list>`, set `decided`, and move the submission to `rejected/`.
8. `docker rm` the container.
9. On failure, send the pointer (section 8.3). Notification problems are reported, never raised.

Also, for every submission with `run_status: running` that has no run container at all, finish it as failed with reason `run failed: run container disappeared`.

### 7.3 Accept and reject

**Accept** (`review.accept`), under the lock, requires state `waiting` and `run_status: succeeded`:

1. Build `history/tasks/<task>/submissions/.tmp_v<N>/` with `code/` (copied from the submission's `code/`), `manifest.yml` (from `code/manifest.yml`), `provenance.yml` (copy of `record.yml`), and `logs/`.
2. Build `history/tasks/<task>/artifacts/.tmp_v<N>/` from `out/`.
3. Make both trees read-only (files `0444`, directories `0555`), rename them to `v<N>`.
4. Write `decided` into `status.yml`, delete the submission's `code/` and `out/`, and move it to `accepted/`.
5. Send the pointer.

Copies never follow symlinks (SR-4). If `history/tasks/<task>/submissions/v<N>` or `artifacts/v<N>` already exists, accept fails without changes (this can only happen after manual tampering).

**Reject** (`review.reject`), under the lock, requires state `waiting` and `run_status` `not_run` or `succeeded`: delete `out/` if present, write `reason` and `decided`, move to `rejected/`, send the pointer.

### 7.4 Recovery (SR-9)

All state changes are ordered so that the last step is a single `rename`. Recovery runs in the preamble and completes or cleans up interrupted operations:

| Leftover | Action |
|---|---|
| `runs/waiting/v<N>.tmp/` | Ingest was interrupted after moving the bundle. Rename to `v<N>` if `status.yml` exists; otherwise move the bundle back to the drop directory and delete the directory. |
| `history/tasks/<task>/{submissions,artifacts}/.tmp_v<N>/` | Accept was interrupted. Make writable, delete. |
| A `waiting` submission whose `v<N>` exists in both history directories | Accept was interrupted after publishing. Complete steps 4 and 5 of accept. |
| A `waiting` submission with `decided` set | Reject or a failed finish was interrupted before the move. Complete the move to `rejected/`. |

### 7.5 Run container

Started by `docker.run_detached` with:

- name `hermetic_run_<task>_v<N>`, labels from README 6.3, `--user hermetic`;
- mounts `code/` at `/workspace:ro`, each declared input at `/hermetic/history/<path>:ro`, `out/` at `/hermetic/out`;
- environment `HERMETIC_TASK`, `HERMETIC_OUT_DIR=/hermetic/out`;
- `--cpus` and `--memory` when configured;
- no `--rm`, so the container remains for finishing;
- command `hermetic-agent _run`.

`hermetic-agent _run` (`runner.run`):

1. Print one line `HERMETIC_ENV {"python": "...", "uv": "..."}` (JSON) to stdout, with the versions of the interpreter that will be used and of uv.
2. Run `uv sync --locked --no-install-project` with `UV_PROJECT_ENVIRONMENT=/home/hermetic/venv`, in `/workspace`.
3. Run `/home/hermetic/venv/bin/python main.py` in `/workspace`, passing through stdout, stderr and the exit code. If step 2 fails, exit with its exit code.

The Python version is determined by `uv python find` after the sync. No extra mount is needed for the environment report; it is read from the logs.

## 8. Tasks, containers and notification

### 8.1 Task creation

Under the lock:

1. Validate the name; refuse existing tasks; refuse if the image does not exist locally.
2. Create `tasks/<task>/{workspace,claude,submissions,runs/waiting,runs/accepted,runs/rejected}`.
3. Copy the workspace template into `workspace/` and `CLAUDE.md` into `claude/`, substituting the task name.
4. Run a one-shot container (`docker run --rm`) with the image, `--user hermetic`, `workspace/` mounted at `/workspace`, command `hermetic-agent _bootstrap`, which runs `uv lock`, `git init`, sets `user.name` to `hermetic agent (<task>)` and `user.email` to `<task>@hermetic.local` in the repository configuration, and commits everything as `Initial workspace` (FR-TASK-3, FR-TASK-4).

Running git and uv inside the container keeps SR-5 intact and guarantees that the lock file is generated by the image's uv.

### 8.2 Container up

1. If `hermetic_<task>` is running, print that and return (FR-CONT-6). If it exists but is stopped, remove it.
2. Refuse if the image does not exist locally (FR-CONT-1).
3. `docker run -d` with name, labels, `--user hermetic`, the five mounts of README 6.3, `--workdir /workspace`, and environment `HERMETIC_TASK`, `HERMETIC_OUT_DIR=/workspace/out`, `CLAUDE_CONFIG_DIR=/home/hermetic/.claude` and `CLAUDE_CODE_OAUTH_TOKEN`. The token is passed as `-e CLAUDE_CODE_OAUTH_TOKEN` with the value set only in the `docker` subprocess's environment, so it never appears in a process argument list.
4. The image's entry point (section 9) starts tmux and Claude Code.

### 8.3 Notification (`notify.send(project, task, line)`)

1. If `hermetic_<task>` is not running (including paused), return `not delivered: agent container not running`.
2. `docker exec hermetic_<task> tmux display -p -t hermetic '#{pane_current_command}'`. If it fails or prints `bash`, `sh` or `zsh`, return `not delivered: Claude Code not running`.
3. `docker exec hermetic_<task> tmux send-keys -t hermetic -l <line>`, then `docker exec hermetic_<task> tmux send-keys -t hermetic Enter`.

The caller prints `agent notified` or the reason it was not (FR-NOT-3). `--quiet` skips the call entirely.

## 9. Image

`docker/Dockerfile`:

- Base: `debian:bookworm-slim`.
- Packages: `ca-certificates`, `curl`, `git`, `tmux`, `procps`, `tini`.
- uv: copied from the official `ghcr.io/astral-sh/uv` image into `/usr/local/bin`.
- User `hermetic` with UID 1000 and home `/home/hermetic`; `/home/hermetic/.claude` exists and is owned by it.
- Claude Code: installed for user `hermetic` with the official native installer, so it needs no Node.js.
- Hermetic: the repository is copied to `/opt/hermetic` and installed for user `hermetic` with `uv tool install /opt/hermetic`; `~/.local/bin` is on `PATH`.
- `ENTRYPOINT ["tini", "--"]`, `CMD ["/opt/hermetic/docker/entrypoint.sh"]`. Run containers and the bootstrap container override the command.

`docker/entrypoint.sh` (agent container):

1. Start tmux session `hermetic` detached, in `/workspace`, running `bash -lc 'claude --dangerously-skip-permissions <remote-control option>; exec bash'`, so that the pane falls back to a shell when Claude Code exits (FR-CONT-4, FR-CONT-5).
2. `exec sleep infinity`, so the container lives independently of Claude Code.

The exact way to enable Remote Control and to avoid first-run prompts is settled by spikes S2 and S1 (section 11).

The image is built manually: `docker build -t hermetic-agent:dev -f docker/Dockerfile .`.

## 10. File formats

All YAML files are written with `yaml.safe_dump(sort_keys=False)` through an atomic write. Times are UTC in ISO 8601 with a `Z` suffix.

### 10.1 `.hermetic.yml`

```yaml
image: hermetic-agent:dev
run:
  cpus: 4        # optional
  memory: 16g    # optional
```

### 10.2 `status.yml`

```yaml
task: rtt_study
version: v3
commit: 3f1c...e9a0
submitted: 2026-12-03T10:15:00Z
run_status: succeeded      # not_run | running | succeeded | failed
started: 2026-12-03T10:20:11Z
reason: null               # set on rejection
decided: null              # set on acceptance or rejection
```

### 10.3 `record.yml`

```yaml
task: rtt_study
version: v3
commit: 3f1c...e9a0
submitted: 2026-12-03T10:15:00Z
code_tree:                 # output of git ls-tree -r -l, one entry per line
  - "100644 blob 8ab6... 1234\tmain.py"
environment:
  image: hermetic-agent:dev
  image_id: sha256:...
  platform: linux/arm64
  python: 3.13.1
  uv: 0.12.17
  cpus: 4
  memory: 16g
inputs:
  - path: tasks/rtt_study/artifacts/v2/ping_cleaned.parquet
    files:
      - path: tasks/rtt_study/artifacts/v2/ping_cleaned.parquet
        sha256: ...
        size: 123456
execution:
  started: 2026-12-03T10:20:11Z
  finished: 2026-12-03T10:31:40Z
  exit_code: 0
outputs:
  - path: rtt_by_country.parquet
    sha256: ...
    size: 2048
success: true
failure: null              # reason when success is false
```

## 11. Spikes

These experiments must be done before phase 3 of section 13, and their results recorded in section 12. Each answers a question the design depends on.

| ID | Question | How to test | Design impact if the answer is no |
|---|---|---|---|
| S1 | Does Claude Code start non-interactively in the container with `CLAUDE_CODE_OAUTH_TOKEN` and `CLAUDE_CONFIG_DIR` on a bind mount, without first-run prompts (theme, folder trust, permission-mode warning)? | Build the image, run a container with the mounts, start Claude Code in tmux, attach and observe. | Pre-seed the configuration directory at `task create` with the settings that skip the prompts. |
| S2 | How is Remote Control enabled for a session started in tmux, and does it work with token authentication? | Check `claude --help` and the documentation in the image's version; connect from the Claude app. | If no flag exists, have the entry point send the enabling command into the session with `tmux send-keys` after start-up. |
| S3 | Does `tmux send-keys -l` followed by `Enter` deliver a line as a user message to Claude Code, both when idle and when busy? What does `#{pane_current_command}` print while Claude Code runs? | Send lines into a running session and observe. | Adjust the pointer sending (for example a short delay before Enter) and the shell detection list. |
| S4 | On Docker Desktop for macOS, do bind-mounted files keep the host permissions (read-only history visible as read-only inside, `0444` files not writable by UID 1000), and is `rename` atomic on the host side? | Mount a test directory and probe from a container. | Rely on `:ro` mounts only (already required) and document the limitation. |

## 12. Decisions and spike results

Record here every choice made during implementation that this document did not settle, and the result of each spike.

| Date | Item | Decision or result |
|---|---|---|
| 2026-12-03 | Phase 1: `gitops.py` and `tasks.py` | `init` must create the mirror (FR-INIT-2) and all host git calls go through `gitops.py`, so phase 1 adds `gitops.py` with only `_git` (safe environment of 6.1) and `init_mirror` (`git -c init.defaultBranch=main init --bare --quiet`). `tasks.py` holds `init_project` and the template helpers; the rest of both modules comes in later phases. |
| 2026-12-03 | Template file names | Templates live in `src/hermetic/templates/`: `hermetic.yml`, `secrets.env`, `workspace/{main.py,manifest.yml,pyproject.toml,python-version,gitignore}` and `research_context.md` (the `CLAUDE.md` template). Dotfiles are stored without the dot so packaging and git do not treat them specially, and the `CLAUDE.md` template is not named `CLAUDE.md` so coding agents working on this repository do not load it as their own instructions. `__TASK__` is replaced by the task name. |
| 2026-12-03 | `init` details | Files are created with `O_EXCL`/`O_NOFOLLOW`, so an existing file or symlink is never overwritten or written through. `.hermetic.secrets.env` is created with mode `0600`. A `.gitignore` entry also counts as present when written as `.hermetic`, `/.hermetic/`, `/.hermetic` or `/.hermetic.secrets.env`; missing entries are appended (adding a final newline first if needed). `init` does not create `.hermetic/lock`; `lock.py` creates it on first use. If something that should be a directory exists as a file, `init` fails. |
| 2026-12-03 | Project lookup | `Project.find` checks only the current directory (no search of parent directories), as section 3 says. A symlinked `.hermetic.yml` is rejected by `Project.find` (it is read without following symlinks anyway). Commands not implemented yet still locate the project, load the configuration and validate their `<task>`/`<version>` arguments before failing with "not implemented yet". |
| 2026-12-03 | `.hermetic.yml` values | `run` may be omitted or empty. `run.cpus` is a positive number (int or float, not a string). `run.memory` is a string or integer matching `<positive integer>[bkmg]` (case-insensitive), Docker's format. Unknown keys fail; if an unknown key looks like a secret (contains token, secret, password or key), the hint says secrets belong in `.hermetic.secrets.env`. `run.cpus` must also be finite. YAML syntax errors in any file read through `fsutil.read_yaml` report only the line and column, never the error text, which can quote file content (and so secrets). |
| 2026-12-03 | `.hermetic.secrets.env` format | `KEY=VALUE` lines; blank lines and `#` comments ignored; an optional leading `export ` is accepted; one pair of surrounding quotes stripped from the value. Only `CLAUDE_CODE_OAUTH_TOKEN` is allowed; other keys and malformed lines fail with the line number, never the value. |
| 2026-12-03 | Manifest strictness | Unknown top-level keys are rejected (catches typos such as `output:`). Duplicate inputs or outputs are rejected, and outputs may not overlap (one inside another, e.g. `figures/` and `figures/a.png`). Besides the README rules (no `..`, no leading `/`, no empty components), paths may not contain `.` components, control characters (below 0x20 and 0x7f), `:` or `,` (they would break Docker volume arguments and one-line reasons); `names.relpath_problem` enforces this for every relative path, and file names may not contain control characters either. A trailing `/` on an input is allowed and dropped. All problems are reported together. `manifest.yml` is read without following a symlink. |
| 2026-12-03 | Output rule details | A declared output is invalid if it has the wrong type (file vs. directory), is a symlink or special file, or is a directory containing anything other than regular files and directories (checked recursively). An invalid output fails the run like a missing one. `outputs.clean` computes the report first, then deletes undeclared entries and invalid outputs, and returns that report so the failure reason can name invalid outputs (reasons: `missing outputs: ...`, `invalid outputs: <output> (<why>)`). Real directories that are ancestors of declared outputs are kept; an ancestor that is not a real directory is undeclared and removed. An empty declared directory is valid. An unreadable directory inside a declared directory output makes it invalid; an unreadable ancestor directory is treated as undeclared and removed. Evaluating and cleaning is a single pass that does not descend into undeclared or invalid entries (cleaning deletes them as it goes); unexpected `OSError`s become a `HermeticError`. |
| 2026-12-03 | `fsutil` details | Trees are traversed by `fsutil.Walker` through directory file descriptors (`openat`, `scandir` on an fd, and `fchmodat`/`unlinkat` relative to the parent), so path length and depth do not matter (hostile trees deeper than `PATH_MAX` are handled). To stay within the open-file limit only the current directory is kept open; after a subdirectory, its parent is reopened through `..` and checked by device and inode, and any mismatch aborts with an error. Unreadable directories are reported, not descended into. `walk`, `copy_tree`, `make_read_only`, `delete_tree` and output cleaning all use it. Files are opened with `O_NOFOLLOW` and `O_NONBLOCK` (so a FIFO never blocks) and checked to be regular with `fstat`. `copy_tree` recreates symlinks as symlinks with the same target, refuses special files, and writes files with mode `0644` or `0755` (executable if any execute bit was set). `delete_tree` makes directories writable first, so it deletes read-only and unreadable trees; it removes a symlink itself, never its target. |
| 2026-12-03 | `status.yml` details | Field order is that of 10.2. Times are written as strings (PyYAML quotes them); unquoted timestamps, which PyYAML reads as datetimes, are accepted when reading. Unknown keys, invalid names, a commit that is not 40 or 64 lowercase hex characters, or an unknown `run_status` make the file invalid. `state.move` only moves from `waiting` to `accepted` or `rejected` (FR-REV-7) and refuses an existing destination. Listings consider only real directories named `v<N>`, skipping `v<N>.tmp` and `invalid_*`. |
| 2026-12-03 | `lock.py` | `project_lock(project, blocking=True)` waits indefinitely by default; `blocking=False` raises a `HermeticError` if another process holds the lock. The lock file is opened with `O_NOFOLLOW`. |
| 2026-12-03 | Local and editable sources in `uv.lock` | The check "`uv.lock` contains no local or editable sources" (README 6.2, phase 2) exempts the root project's own entry (`source = { virtual = "." }` or `source = { editable = "." }`), which `uv lock` always writes for the workspace itself; every other package with a `path`, `directory`, `editable` or `virtual` source is refused. Otherwise the unmodified workspace template would be rejected. |
| 2026-12-03 | Git environment | `gitops._git` starts from the host environment with every `GIT_*` variable removed (so variables such as `GIT_DIR` or `GIT_CONFIG_COUNT` cannot redirect or reconfigure host git), then adds the safe variables of 6.1. Error messages name the git subcommand. |
| 2026-12-03 | Phase 2: ingest order | The drop file is never kept or trusted as a file. Ingest creates `runs/waiting/v<N>.tmp/` and copies the drop file's bytes (opened with `O_NOFOLLOW`/`O_NONBLOCK`, regular files only; anything else at that moment is ignored as in FR-ING-2) into a new host-created `bundle` there, fsynced, so a hard link or open descriptor held by the agent cannot change what is verified or kept. Only the copy is parsed and fetched. On success the drop file is deleted, `status.yml` written and the tmp directory renamed to `v<N>`; every mkdir, rename and unlink is followed by an fsync of the directories involved. A bad bundle is rejected by moving the host copy to `runs/rejected/invalid_<timestamp>_v<N>/` (named `v<N>.bundle`, with a one-line `reason.txt`), deleting the drop file and any mirror ref created; duplicates are rejected from the drop directory directly. Rejection directories are built as `.invalid_..._v<N>.tmp` and renamed into place; a name clash (same version rejected twice in one second) appends `-<n>` to the timestamp. |
| 2026-12-03 | Phase 2: bundle header and fetch | v3 capability lines are accepted only for `@object-format=sha1` or `sha256` (sha256 switches the expected object id length); anything else, such as `@filter`, makes the bundle malformed. Reference names must be printable ASCII without spaces. The fetch is `git --git-dir=<mirror> fetch --quiet --no-tags --no-write-fetch-head <absolute bundle path> +<sha>:refs/hermetic/<task>/v<N>`; the forced update only matters when a ref was left behind by an interrupted ingest, since duplicate versions are rejected before. After the fetch the object must be a commit and the ref must resolve to it. |
| 2026-12-03 | Phase 2: tree export | Tree paths must be valid UTF-8 and may not be empty, absolute, or contain empty, `.`, `..` or `.git` (any case) components. Only modes 100644, 100755 and 120000 are exported; submodules (160000) are refused. Every parent directory is opened with `O_NOFOLLOW` relative to the previous one and files are created with `O_EXCL`, so an entry can never be written through a symlink or over another entry; on case-insensitive file systems a tree containing `A` (symlink) and `a/x` is therefore refused. File modes are set with `fchmod` (umask-independent). Symlink targets are recreated verbatim and never followed. Symlink targets longer than 4096 bytes are refused before reading, and any `OSError` or `ValueError` while writing an entry (for example a NUL byte in a symlink target) becomes `cannot export <path>: ...`. On failure the partial directory is left for the caller to delete. `gitops.git`, `mirror_args` and `workspace_args` give one code path for the host (mirror only) and the agent (its workspace only). |
| 2026-12-03 | Phase 2: submission checks | Required root files must be regular files (a symlink counts as missing). Each declared input is checked component by component with `lstat`: a symlink anywhere on the path is refused, intermediate components must be directories and the last must be a regular file or directory. `uv.lock` (parsed with `tomllib`) may contain only `registry` sources whose value is an `http`/`https` URL with a host, and `git` sources whose URL uses `https`, `ssh` or `git+ssh`, has a host, and ends with `#` plus a full 40- or 64-character lowercase commit id. The root exemption (`virtual = "."` or `editable = "."`) applies only to the package whose name equals `[project].name` of the committed `pyproject.toml` (PEP 503-normalised); a `pyproject.toml` without a name is itself a problem. `path`, `directory`, `editable`, `virtual` (other than the root) and `url` sources are refused, following README 4.8 ("only registry and pinned git sources"). All problems are reported together. |
| 2026-12-03 | Phase 2: `hermetic-agent submit` | Implemented in a new module `agent.py` (logic) with printing in `agent_cli.py`. Locations default to the container paths and can be overridden with `HERMETIC_WORKSPACE_DIR`, `HERMETIC_HISTORY_DIR`, `HERMETIC_RUNS_DIR` and `HERMETIC_SUBMISSIONS_DIR` (used by tests). Uncommitted changes are anything `git status --porcelain` prints, including untracked files that are not ignored. HEAD is exported with `gitops.export_tree` into a temporary directory and checked with `checks.run`. The next version also counts `runs/rejected/invalid_*_v<N>` and `runs/waiting/v<N>.tmp`, so numbers are never reused. The bundle is written to `.submit-*.tmp` in the drop directory, its header is checked to contain exactly HEAD, it is fsynced, and it is published as `v<N>.bundle` with `os.link` (which fails if the name exists, so nothing is ever replaced), then the temporary name is removed. If hard links are unsupported (possible on Docker Desktop bind mounts), it falls back to check-then-rename. A missing drop directory is a clear error. |
| 2026-12-03 | Phase 2: preamble and `sub ps` | `cli.preamble` locates the project, loads the configuration, validates `<task>`/`<version>` arguments, then under the lock runs ingest recovery (`ingest.recover`), ingest, and `finish_exited_runs` (an empty hook until phase 4). Every agent-derived string printed by either CLI (descriptions, file names, reasons, git and error messages) goes through `display.safe`, which replaces non-printable characters (anything not `str.isprintable()`, including C1 controls 0x7f-0x9f) with `?`; error messages keep newlines only. Ingest results are printed to stderr (`ingested ...`, `rejected submission file ...`, warnings for files that could not be handled), keeping stdout for the command's output. `sub ps` reads each submission's description from `<commit>:manifest.yml` in the mirror (up to 1 MiB; `(no manifest)` or `(invalid manifest)` otherwise), so it works in every state. `invalid_*` entries are not listed by `sub ps -a`; they are not submissions with a run status. |
| 2026-12-03 | Host failures during ingest | A failure is treated as the host's, not the bundle's, when the mirror fails a `rev-parse --is-bare-repository` check before the fetch, or when git's error text contains one of: `cannot lock ref`, `unable to create`, `.lock': file exists`, `no space left`, `disk quota`, `read-only file system`, `permission denied`, `not a git repository`, `unable to write`, `insufficient permission` (`gitops.HostGitError`). Unexpected `OSError`s while copying or publishing are treated the same way. The drop file is then left in place, the tmp directory removed, and an error reported ("left in place, will retry"); the next command retries. Everything else that fails while reading or fetching the bundle rejects it. This is a heuristic: an unrecognised host failure rejects a good bundle, and the agent can submit again. |
| 2026-12-03 | Ingest recovery | Each leftover is recovered independently; a failure becomes a `warning:` message and never stops the preamble or the other entries. `runs/waiting/v<N>.tmp/` with `status.yml` (and no existing `v<N>`) is renamed into place. Without `status.yml`, the mirror ref `refs/hermetic/<task>/v<N>` is deleted; if the original drop file is still there the copy is discarded, otherwise the copy is moved back to the drop directory to be ingested again. `runs/rejected/.invalid_*_v<N>.tmp/` is renamed into place, with `reason.txt` reconstructed as `interrupted during rejection` if missing. `cli.main` also reports any unexpected `OSError` as `error: ...` with a hint instead of a traceback. |
| 2026-12-03 | Size limits | `ingest.MAX_BUNDLE_BYTES` = 2 GiB (a larger drop file is rejected while copying); `gitops.MAX_TREE_ENTRIES` = 200 000 files, `gitops.MAX_EXPORT_BYTES` = 10 GiB total (from `ls-tree -l` sizes, checked before writing anything) and `gitops.MAX_SYMLINK_TARGET` = 4096 bytes; exceeding them fails the export with a clear message (a failed submission check for `hermetic-agent submit`, and for the host run in phase 4). |
| 2026-12-03 | Development tooling | Ruff is a development dependency alongside pytest (rule sets E, F, W, I, B, UP, SIM, RUF, PTH, S, C4; S603/S607 ignored because subprocess calls never use a shell and find git/docker on `PATH`). The build backend is hatchling. |

## 13. Implementation plan

Each phase ends with its tests passing. Requirement coverage is listed so every requirement is implemented exactly once.

| Phase | Content | Requirements |
|---|---|---|
| 1. Foundations | Package skeleton, `errors`, `names`, `paths`, `config`, `fsutil`, `lock`, `manifest`, `outputs`, `state`; `init`. Unit tests for all. | FR-INIT-*, FR-CONF-*, SR-3, SR-4, SR-8, NFR-3, NFR-4 |
| 2. Submissions without Docker | `gitops`, `checks`, `ingest`; `hermetic-agent submit`; recovery of ingest. Tests with real git repositories and crafted bundles (valid, prerequisites, two heads, garbage, duplicate). | FR-AGENT-1, FR-AGENT-5 to 8, FR-ING-*, SR-5, SR-9 (ingest) |
| 3. Image and containers | Spikes S1 to S4; Dockerfile, entry point; `task create` with bootstrap, `task rm`, `task ps`; `container up`, `down`; `notify`. | FR-TASK-*, FR-CONT-*, FR-NOT-*, SR-1, SR-2, SR-7 |
| 4. Runs | `runner`, `runs.start`, `runs.finish_exited`, `provenance`; `sub run`, `sub logs`; `hermetic-agent test`. | FR-RUN-*, FR-AGENT-2 to 4, FR-PROV-*, SR-6 |
| 5. Review | `review.accept`, `review.reject`, full recovery; `sub ps`, `sub inspect`. | FR-REV-*, SR-9 |
| 6. Acceptance | Acceptance scenarios AS-1 to AS-15 on the researcher's machine, automated in `tests/docker/` where possible. | AS-*, NFR-1, NFR-2, NFR-5, NFR-7 |

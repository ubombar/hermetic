# Hermetic implementation design

How Hermetic is implemented. Read `docs/README.md` and `docs/REQUIREMENTS.md` first; requirement identifiers refer to the latter. Where this document is silent, choose the simplest implementation that satisfies the requirements and record the choice in section 9.

## 1. Technology

| Concern | Choice |
|---|---|
| Language | Python 3.13+, one package `hermetic`, one console script `hermetic`. |
| Installation | `uv tool install --editable .` from this repository. |
| Dependencies | PyYAML only. Tests: pytest. Lint: ruff. |
| Command line | `argparse`. |
| External tools | `uv`, `git` (only in `hermetic new`), through `subprocess`. Hermetic never runs `claude`. |
| Locking | `fcntl.flock` on `.hermetic/lock`. |

## 2. Modules

| Module | Responsibility |
|---|---|
| `errors.py` | `HermeticError(message, hint=None)`. The CLI prints `error:` and `hint:` and exits 1. |
| `names.py` | Task name rule; validation of relative paths (no `..`, no leading `/`, no empty parts, no control characters). |
| `project.py` | `Project`: the root and every path under `.hermetic/` (the only place paths are built). Finding the root: `HERMETIC_ROOT` when `HERMETIC_TASK` is set, otherwise search upwards from the working directory. Lock context manager. |
| `config.py` | Loads and validates `.hermetic.yml`. |
| `fsutil.py` | Atomic text write; copy a tree without following symlinks, with an exclusion list; delete a tree including read-only ones; make a tree read-only or writable; SHA-256 of a file; hash every file of a tree. |
| `manifest.py` | Parses and validates `manifest.yml` into `Manifest(description, methodology, inputs, outputs)`. |
| `meta.py` | Reads and writes `meta.yml` (`Meta` dataclass, atomic write). Status constants and allowed transitions. |
| `templates/` | Workspace template, fixed `CLAUDE.md` rules, `COORDINATOR.md`, `.hermetic.yml` template. |
| `settings.py` | Writes the `env` block of a workspace's `.claude/settings.json` (section 5). |
| `links.py` | Refreshes `.docs` and `.tasks/` in every non-frozen workspace and writes their environment files. |
| `run.py` | The run (section 4). |
| `commands.py` | One function per command; enforces agent restrictions (FR-AG-1, FR-AG-2). |
| `cli.py` | Argument parsing, output formatting, error printing. The only module that prints. |

## 3. Command behaviour

| Command | Steps |
|---|---|
| `init` | Create files and folders if missing (FR-INIT-1); add the import line to `CLAUDE.md` (FR-INIT-2). |
| `new` | Under the lock: validate; copy the template into `workspace/` (dotfiles stored without the dot in `templates/workspace/`); write `CLAUDE.md` (brief + fixed rules); `uv lock` in the workspace; `git init`, `git add -A`, `git commit -m "Initial workspace"` with a repository-local identity `hermetic agent (<task>)` / `<task>@hermetic.local`; write `meta.yml`; refresh links (which writes `.claude/settings.json`). |
| `run` | Section 4. |
| `fail` | Under the lock: check status; update `meta.yml`; freeze. |
| `accept` / `reject` | Under the lock: check status is `ready`; update `meta.yml`; freeze; `accept` then refreshes links. |
| `share` / `unshare` | Under the lock: check `accepted`; make `meta.yml` writable, update `shared`, make it read-only again; refresh links. |
| `status` | Read every `meta.yml`; print a table or one task's details. |

Freezing: `chmod` every directory to `0555` and every file to `0444` (`a-w`), without following symlinks; symlinks are left as they are.

## 4. The run

1. Resolve the task (FR-AG-1) and check its status. Take the lock for the whole run; runs of the same project are therefore serial, which is acceptable for the first version.
2. Parse and validate the manifest; check required files.
3. Resolve inputs. For `.docs/<rest>` the source is `.hermetic/docs/<rest>`. For `.tasks/<t>/<rest>` the source is `.hermetic/tasks/<t>/<rest>`, and `<t>` must be accepted and shared. The source must exist; it is resolved with `os.path.realpath` and must remain inside `.hermetic/docs/` or `.hermetic/tasks/<t>/` respectively.
4. Snapshot: delete `code/`, copy the workspace into it with the exclusions of FR-RUN-4, without following symlinks (symlinks are copied as symlinks). Hash every regular file.
5. Read the git commit, if any, from `workspace/.git/HEAD` and the ref it names (`refs/...` file or `packed-refs`), without running git. Uncommitted changes cannot be detected without git and are not recorded.
6. Create a temporary directory with `tempfile.mkdtemp(prefix="hermetic-run-")`. Copy the snapshot into `<tmp>/work/`. For each input, create its parent directories in `<tmp>/work/` and a symlink at the declared path pointing to the source. Create `<tmp>/out/`.
7. Run `uv sync --locked --no-install-project` in `<tmp>/work/` with `UV_PROJECT_ENVIRONMENT=<tmp>/venv`. If it fails, the run fails.
8. Run `<tmp>/venv/bin/python main.py` in `<tmp>/work/` with `HERMETIC_OUT_DIR=<tmp>/out` and `HERMETIC_DB=submission__<task>`, `HERMETIC_TASK` removed from the environment. Stream stdout and stderr to the terminal and to `run.log` (both streams merged).
9. Evaluate the outputs (FR-RUN-7). On success, replace `artifacts/` with copies of the declared outputs at their declared relative paths and hash them. On failure, empty `artifacts/` and record the cause in `run.log` and `meta.yml`.
10. Record versions: `python --version` of the environment, `uv --version`, `platform.mac_ver()`.
11. Write `meta.yml` (atomically): `run` with `started`, `finished`, `exit_code`, `success`, `failure`, `started_by` (`agent` if `HERMETIC_TASK` is set, else `coordinator`), `git_commit`, `code` (path → hash), `inputs` (path → list of file hashes), `outputs` (path, size, hash), `environment`; plus `description` and `methodology`; and the new status.
12. Delete the temporary directory. Print a summary: success or failure, artifacts list, where the log is.

## 5. Task environment file

`<workspace>/.claude/settings.json`, Claude Code's project settings for the workspace. `settings.write_settings` reads the file if it exists (invalid JSON or a non-object is an error; the file is never overwritten then), sets the three keys of its `env` block and writes it back atomically, keeping every other key and variable:

```json
{
  "env": {
    "HERMETIC_TASK": "<task>",
    "HERMETIC_ROOT": "<project root>",
    "HERMETIC_DB": "test__<task>"
  }
}
```

Hermetic writes no sandbox or permission settings: task sessions use the researcher's own Claude Code settings. `.claude/` is in the workspace's `.gitignore` and is excluded from run snapshots.

## 6. Templates

| Template | Contents |
|---|---|
| `workspace/main.py` | Reads `HERMETIC_OUT_DIR` (default `out`), creates it, writes `hello.txt`. |
| `workspace/manifest.yml` | Description, methodology placeholders, no inputs, output `hello.txt`. |
| `workspace/pyproject.toml` | `name = "<task>"`, `version = "0.1.0"`, `requires-python = ">=3.13"`, no dependencies. |
| `workspace/python-version` | `3.13` |
| `workspace/gitignore` | `out/`, `.venv/`, `.tasks`, `.docs`, `__pycache__/`, `.claude/` |
| `claude_rules.md` | The fixed rules of README 6.3, appended to the brief in the workspace's `CLAUDE.md`. |
| `COORDINATOR.md` | README 6.5. |
| `hermetic.yml` | Comments only (no settings). |

## 7. Tests

- Unit tests per module in `tests/`.
- End-to-end tests in temporary directories: AS-1 to AS-6 with real `uv` and `git` (no network needed: the template has no dependencies).
- The environment file is tested by comparing the generated JSON; AS-7 to AS-9 are checked manually with the researcher.

## 8. Implementation plan

One phase: implement all modules and tests, review, fix, then run AS-1 to AS-6 automatically and AS-7 to AS-9 with the researcher.

## 9. Decisions and experiment results

| Date | Item | Decision or result |
|---|---|---|
| 2026-12-03 | Sandbox experiment (Claude Code 2.1.287) | Sandbox blocks writes outside the workspace for Bash and child processes, including through symlinks and `chmod`. Settings must be passed with `--settings`; workspace settings are partly ignored in untrusted folders. `allowUnsandboxedCommands: false` is required because the model otherwise retries blocked commands outside the sandbox. `excludedCommands` plus an allow rule lets `hermetic run` run unsandboxed while combined commands are forced back into the sandbox. Network is blocked by default and needs `allowedDomains`. |
| 2026-12-03 | Run confinement | Runs are not confined (no Docker, no `sandbox-exec`), by the researcher's decision for the first version. |
| 2026-12-03 | Task identity for agents | `hermetic start` sets `HERMETIC_TASK` and `HERMETIC_ROOT`; commands never infer the task from the working directory, which the agent controls. |
| 2026-12-03 | Snapshot exclusions | The fixed list of FR-RUN-4 is used; git-ignore patterns are not evaluated (that would need git, SR-3). `__pycache__` is excluded at any depth, the other names only at the workspace root. Symbolic links are copied as links and not hashed; sockets, FIFOs and devices are skipped. |
| 2026-12-03 | Pre-run checks | Status, required files, manifest and inputs (FR-RUN-1 to FR-RUN-3) are checked before anything is written: a failing check is an error and leaves `code/`, `artifacts/`, `run.log` and `meta.yml` unchanged. Only failures from `uv sync` on are recorded as failed runs (`exit_code` is null when `uv sync` fails). |
| 2026-12-03 | Manifest strictness | Unknown keys are an error. Path components `.` and empty ones are refused. Inputs must name something below `.docs/` or `.tasks/<task>/` (not the whole folder) and not the task itself. Duplicate or nested inputs, and duplicate or nested outputs, are refused, so no input link is created inside another. An output without a trailing `/` must be a regular file, one with it a directory. |
| 2026-12-03 | Link form | Workspace links are relative (`.docs -> ../../../docs`, `.tasks/<t> -> ../../../<t>`), so the project can be moved. Run-directory input links are absolute links to the real path of the source. Refreshing removes every entry of a workspace's `.tasks/` that is not a link to a shared task. |
| 2026-12-03 | Freeze and share | Freezing removes all write bits (`a-w`, which yields 0555/0444 for normal modes and keeps execute bits). `share`/`unshare` lift the freeze on the task folder itself (not recursively) and on `meta.yml` only, because the atomic rename needs a writable folder, and restore it afterwards. `.hermetic/docs/` is not made read-only: the researcher edits it. |
| 2026-12-03 | Provenance format | `run.inputs` maps each declared input to a list of `{path, sha256}` (one per file of a directory input); `run.outputs` lists every artifact file; `run.environment` has `python`, `uv`, `macos` and `platform`. The run environment drops `HERMETIC_TASK`, `VIRTUAL_ENV` and `UV_PROJECT_ENVIRONMENT` of the caller. |
| 2026-12-03 | `start` | Under the lock it checks the status and refreshes links and settings (so configuration changes apply), then execs `claude` in the workspace. The exec is injectable for tests. In a task session it is allowed only for the own task (FR-AG-2 does not list it). |
| 2026-12-03 | `new` details | If any step fails the task folder is removed. The workspace repository also sets `commit.gpgsign false` and commits with `--no-verify`, so global signing or hooks of the researcher cannot break it. |
| 2026-12-03 | Agent `status` | In a task session `hermetic status` shows the own task only (FR-AG-1). `fail` and `reject` require a non-empty reason. |
| 2026-12-03 | Interrupted runs | After the pre-run checks and before `code/` is touched, `run` hashes the inputs, writes `meta.yml` with status `working` and `run: {in_progress: true, started, started_by}`, empties `artifacts/` and starts `run.log`. `uv sync` and `main.py` run in their own process group (new session); the group is killed after each step. SIGTERM, SIGHUP and SIGINT become an exception that kills the group, removes the temporary directory and records the run as failed (`interrupted by SIGTERM`); later signals during cleanup are ignored. Any other error is recorded as `run aborted by an error: …`. If the hermetic process dies without recording (SIGKILL), `status` shows an `in_progress` run as interrupted when no process holds the lock; `meta.yml` is corrected by the next run. |
| 2026-12-03 | Reading `.git` | Only small regular files are read (`O_NOFOLLOW`, `O_NONBLOCK`, checked with `fstat`; 4 KiB, `packed-refs` 1 MiB); `.git` must be a real directory. The ref in `HEAD` must match `refs/[A-Za-z0-9._/-]+` without `..`, and the result must be 40 or 64 lowercase hex digits, otherwise `git_commit` is null. |
| 2026-12-03 | Workspace links | Before the snapshot, every symbolic link in the workspace (outside the excluded folders) must be relative and resolve inside the workspace, otherwise the run is refused with a hint to copy the file or declare it as an input. Remaining links are recorded in `run.code` as `link -> <target>`. |
| 2026-12-03 | Lock holder | The lock is tried without blocking first; when it is held, the command prints `waiting for another hermetic command (<holder>)` to stderr and then blocks. The holder writes `hermetic <command> <task> (pid N)` into `.hermetic/lock` and clears it on release. |
| 2026-12-03 | Link safety, root files, `start` | All chmod calls use `follow_symlinks=False` (falling back to skipping links where unsupported); removals re-check with `lstat` immediately before. Task settings also deny edits of `<root>/CLAUDE.md`, `<root>/.hermetic.yml`, `.hermetic/COORDINATOR.md` and `.hermetic/lock`. `start` refuses when stdin is not a terminal. OS errors are printed as `error:` lines; a permission error on `.hermetic/` gets the hint to run `hermetic run` / `hermetic fail` standalone. |
| 2026-12-03 | Database namespace (`HERMETIC_DB`) | A task owns one database namespace: `hermetic start` sets `HERMETIC_DB=test__<task>` in the session's environment, the run sets `HERMETIC_DB=submission__<task>` for `main.py`. Hermetic only supplies the name and never creates a database; the task's code does (`CREATE DATABASE IF NOT EXISTS`), which the fixed rules of `claude_rules.md` require. `ENV_DB` is defined in `project.py` next to `ENV_TASK`/`ENV_ROOT` and is dropped by the run's base environment together with `HERMETIC_TASK`, so a `test__<task>` value inherited from a task session reaches neither `uv sync` nor `main.py`; `main.py` always sees `submission__<task>`. |
| 2026-12-04 | No `start`, no sandbox (researcher's decision) | Hermetic deals only with the agent's environment, not with Claude Code processes. `hermetic start` and the generated `claude-settings.json` (sandbox, permissions, `--settings`, `--remote-control`, `--model`) are removed, with the `model` and `allowed_domains` keys of `.hermetic.yml`. In practice the separate `claude` process asked for every permission again, did not appear as a normal session with a folder in the Claude app, and its sandbox blocked connections to a local ClickHouse port-forward (EPERM). Instead `new` (and every link refresh of a non-frozen task) writes `HERMETIC_TASK`, `HERMETIC_ROOT` and `HERMETIC_DB=test__<task>` into the `env` block of `<workspace>/.claude/settings.json`, and the coordinator starts task sessions from the Claude app with the workspace as working folder. The fixed rules now say never to edit `.claude/` and to message "the coordinator session" instead of a session named `hermetic`; the standalone-command rule and the CLI's standalone hint, which existed only because of the sandbox, are gone. Agent writes are no longer OS-confined (README 4.9). Entries above about the sandbox, `start` and the settings file are superseded. |

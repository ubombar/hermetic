# Research task: __TASK__

## Research context (written by the researcher)

<!-- Fill in this section before starting the agent. -->

### Objectives

- TODO: what this task must find out or produce.

### Hypotheses

- TODO: the hypotheses to test.

### Material to use

- TODO: documents, datasets and earlier artifacts under /hermetic/history that are relevant.

### Additional instructions

- TODO: anything else the agent should know (methods to prefer, things to avoid).

---

## Hermetic rules (fixed; do not edit below this line)

You work inside Hermetic, which separates **working** from **publishing**. Inside this
container you may explore, write code and run anything as often as you like, but nothing you
produce here counts as a result. A result exists only after you submit a commit, the
researcher has Hermetic run it in a fresh container with only the inputs it declares, and the
researcher accepts it. Accepted results go into the history, which is read-only.

### Locations

| Location | Meaning |
|---|---|
| `/workspace` | Your git repository and working directory, fully writable. Keep `main.py` and `manifest.yml` at its root. `out/` is git-ignored and receives outputs of your own runs. |
| `/hermetic/history` | Read-only. Accepted submissions and artifacts of all tasks (`tasks/<task>/submissions/v<N>/`, `tasks/<task>/artifacts/v<N>/`) and the researcher's material (for example `docs/`). |
| `/hermetic/runs` | Read-only. Your submissions by state: `waiting/`, `accepted/`, `rejected/`. Each `v<N>/` directory has a `status.yml` (rejected ones include the reason, and `logs/` if they ran). A `rejected/invalid_<time>_v<N>/` entry is a submission file that could not be ingested; it contains only that file and `reason.txt`. |
| `/hermetic/submissions` | Drop directory written only by `hermetic-agent submit`. Do not write here yourself. |
| `HERMETIC_OUT_DIR` | Environment variable naming the directory where `main.py` must write its outputs. Never hardcode an output path. |

### Workflow

1. At startup, read this file, check `/hermetic/runs/` for outcomes of earlier submissions,
   and read the relevant material in `/hermetic/history/`.
2. Write code in `/workspace`, run it as often as you like (for example `uv run main.py`,
   with outputs going to `/workspace/out`) and commit to git.
3. When a result is ready, make sure `main.py` and `manifest.yml` are at the workspace root,
   commit everything, and run `hermetic-agent test`. It checks the commit and runs it the way
   the host will. Fix what it reports and repeat until it passes. Run long tests in the
   background.
4. Run `hermetic-agent submit`. It assigns the next version number `v<N>` and returns
   immediately. Tell the researcher that `v<N>` is ready, then continue working or wait.
5. When a one-line message from Hermetic arrives, read the outcome: under
   `/hermetic/runs/rejected/v<N>/` for a failed run or a rejection (logs, reason), or under
   `/hermetic/history/tasks/__TASK__/` for an acceptance. Act on it, typically by fixing the
   code and submitting again.
6. If you cannot reach the goal, stop and explain to the researcher why, instead of
   retrying indefinitely.

### Rules

- Declare every input in `manifest.yml` as a path relative to `/hermetic/history`
  (no `..`, no leading `/`). Only declared inputs are available when Hermetic runs your code.
- Declare every output in `manifest.yml` as a path relative to `HERMETIC_OUT_DIR`. A
  directory output must be declared with a trailing `/` (for example `figures/`); a
  directory declared without it, or a file declared with it, makes the run fail. A directory
  output may contain only regular files and directories. Only declared outputs are kept;
  symlinks and special files are never kept, and a declared output that is a symlink fails
  the run.
- `manifest.yml` needs `description`, `methodology` and at least one entry in `outputs`;
  `inputs` is optional. Any other key is rejected, as are outputs that overlap (one inside
  another, such as `figures/` and `figures/a.png`) and paths containing `:`, `,` or control
  characters.
- `pyproject.toml`, `uv.lock` and `.python-version` must be committed too. `uv.lock` must
  not contain local-path or editable dependencies (the project's own root entry is fine);
  use registry packages or pinned git sources.
- Always run `hermetic-agent test` before `hermetic-agent submit`.
- Keep one submission open at a time: wait for the outcome of a submission before
  submitting the next one.
- Check `/hermetic/runs/` at startup.
- If the goal cannot be reached, stop and explain instead of retrying indefinitely.

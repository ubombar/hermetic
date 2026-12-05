# Plan: `hermetic nb` and `hermetic ps` (temporary; delete when merged)

Design: `docs/SPEC.md` §3.4 (`nb`), §3.6 (`ps`), §3.9 (allow-list), §7 (verified marimo
behaviour). Everything there is **proposed, pending the researcher's review**: if the review
changes it, the SPEC wins over this plan.

## Foundation (done, branch `worktree-nb-foundation`)

Shared code every stream builds on. Change it only by agreement (tell the integrator).

- `src/hermetic/nb/lock.py`: the `Lock` record, `write` (0600, atomic), `read` (None if
  missing or stale), `remove` (only its own pid), `require`, `find_all(root)` (main checkout
  and `.claude/worktrees/*`), `GITIGNORE` pattern.
- `src/hermetic/nb/kernel.py`: `execute(lock, script, timeout)` runs a code-mode script with
  `pair execute --url … --notebook …`; a script returns data by printing
  `kernel.MARKER + json`; on timeout the `uvx` process group is stopped, which interrupts the
  cell. `read_cells(lock, ids)` returns `CellState`s (status, code, hide_code, defs, errors,
  output, console). `literal(value)` puts values into scripts safely.
- `src/hermetic/nb/result.py`: `block(cell, image_dir, also_ran)`, `status`, `exit_code`.
- Tests: `tests/test_nb_foundation.py` (no server), `tests/test_nb_live.py` (real server, run
  with `HERMETIC_LIVE_MARIMO=1`; its `live` fixture shows how to start a kernel by hand).

## Streams (in parallel, one worktree each, branched from the foundation)

Each stream owns its files; it does **not** edit `cli.py` (the integrator wires commands) or
another stream's files. Each module returns data or text; `cli` prints. Errors are one-line
`HermeticError`s. Put SPEC section numbers in test docstrings.

| Stream | Builds | Owns |
|---|---|---|
| **A** lifecycle + ps | `nb start` (background process, runs every cell once, writes the lock, idempotent), `nb stop`, `nb open`; `hermetic ps [-a]`; the lock line in `init`'s `.gitignore`; `finish` checks the lock; removes `explore.py`, `open.py` and their tests (`doctor` keeps working) | `src/hermetic/nb/lifecycle.py`, `src/hermetic/ps.py`, `init.py`, `finish.py`, deleting `explore.py`/`open.py` (move `free_port`/`ws_attach`/`notebook_id` into `nb/lifecycle.py`; update the import in `tests/test_nb_live.py`) |
| **B** cells | `nb list`, `show`, `eval`, `append`, `insert`, `replace`, `move`, `rm`, `rerun`; `--sql [--as]`, `--md`; `--timeout`; hidden code; protected positions 1–2; the two-call pattern and the result block with `also ran` | `src/hermetic/nb/cells.py` (+ tests) |
| **C** check + deps | `nb check`, `nb dep add`; `hide_code=True` on the two cells of the notebook template | `src/hermetic/nb/check.py`, `src/hermetic/nb/deps.py`, `templates/notebook.py.template` |

B and C develop against a kernel started like the `live` fixture, without waiting for A.

## Integration (sequential, after the streams)

Merge A → C → B; wire `hermetic nb …` and `hermetic ps` in `cli.py` (exit 2 for hermetic's own
errors in `nb`); the §3.9 allow-list; the template brief (`nb start`, `nb open`,
`nb append …`, `nb check`, `run`, `finish`; drop the `pair execute`/`ctx` instructions);
help text; README, DEVELOPMENT (manual checks), DECISIONS; delete this file; release.

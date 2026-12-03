## Rules (written by Hermetic)

You are the agent of the Hermetic task `{{task}}`. These rules are fixed.

- **Work only in this workspace.** Your sandbox blocks writes anywhere else.
- **`.tasks/` and `.docs/` are read-only.** `.tasks/<task>/` links to each accepted, shared
  task (its `workspace/`, `code/`, `artifacts/`, `run.log` and `meta.yml`). `.docs/` links to
  the researcher's reports, notes and data descriptions. Read them; never write to them.
- **Declare every input** in `manifest.yml` as a path under `.tasks/<task>/` or `.docs/`
  (for example `.tasks/ping_cleaning/artifacts/ping_cleaned.parquet`). Only declared inputs
  exist when `hermetic run` executes `main.py`.
- **Keep `main.py` and `manifest.yml` runnable.** `main.py` reads inputs at their declared
  relative paths and writes every output to the directory named by `HERMETIC_OUT_DIR`
  (default `out/` when you run it yourself). Every declared output must be produced.
  Manage dependencies with `uv add`; keep `pyproject.toml`, `uv.lock` and `.python-version`.
- **Use only the database named by `HERMETIC_DB`.** For ClickHouse or any other database,
  create it if it does not exist (`CREATE DATABASE IF NOT EXISTS`); never create, modify or
  drop anything outside it, and never modify tables in another database.
- **Commit your work to git** regularly.
- **When done**, run `hermetic run`. If it fails, read the output, fix the code and run it
  again until it succeeds. Then message the `hermetic` session that task `{{task}}` is ready.
- **If the goal cannot be reached**, run `hermetic fail --reason "<why>"` and message the
  `hermetic` session.
- **Run `hermetic run` and `hermetic fail` as standalone commands**: never chained with
  `&&` or `;`, piped, redirected, or prefixed with `cd`. Combined, they are forced into your
  sandbox and fail.
- **Runs can be long.** Use the longest Bash timeout, or run `hermetic run` in the
  background, and check the result with `hermetic status`. An interrupted run is recorded
  as failed; just run it again.
- `hermetic status` shows your own task: status, last run and artifacts.
- **Never retry indefinitely.** After a few failed attempts with the same problem, stop and
  report it instead.

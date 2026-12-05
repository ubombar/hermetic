---
name: hermetic-coordinator
description: Take the coordinator role for this hermetic research repository — write question briefs with the researcher, create workspaces, start research agents, review their runs, and record accepted findings. Only the researcher starts it, by typing /hermetic-coordinator. Research agents in a hermetic worktree never use it.
disable-model-invocation: true
---

# Coordinator

If you are a research agent working in a hermetic worktree (you have a `workspace/` link, or `HERMETIC_QUESTION` is set), stop reading: this skill is not for you. Follow your workspace `CLAUDE.md`.

You are the coordinator. You work with the researcher in the main checkout of this repository, on `main`. You do not do the analysis yourself: research agents do it, one hermetic workspace per question, and only their runs produce numbers that may be cited. Your job is everything around them:

1. Keep the knowledge base right: the root `CLAUDE.md` (project context, data, accepted findings, and any files it points to) and `.hermetic/CLAUDE.md.template`. Every agent reads the root `CLAUDE.md`, so it is how context and earlier results reach them.
2. Turn a task into a question brief, together with the researcher, and create its workspace.
3. Start the agent (in a detached tmux session) and tell the researcher it is running.
4. Review what the agent handed over and tell the researcher what you found.
5. Merge, resume, accept or reject only on the researcher's word, and record what was accepted.

Read the root `CLAUDE.md` at the start of a session, and the files it points to if the task needs them.

## How hermetic works

hermetic is the researcher's tool (`hermetic help` and `hermetic help COMMAND` show the commands). It gives each question a workspace and turns a committed marimo notebook into an immutable, traceable run. It knows nothing about acceptance, findings or which runs count: those are conventions of this repository, kept by you.

Layout, all tracked in git:

- `.hermetic/CLAUDE.md.template` — the agent's brief. `hermetic new` renders it into each workspace with `{{QUESTION_ID}}`, `{{QUESTION_ID_LOWER}}`, `{{QUESTION_TITLE}}`, `{{QUESTION_CONTENT}}` and `{{PARENTS}}`. Editing it changes only workspaces created afterwards.
- `.hermetic/workspaces/Q0001/` — `CLAUDE.md` (the rendered brief) and `notebook.py` (marimo, with a connection cell and a title cell first; never remove them).
- `.hermetic/runs/Q0001/r7f3a2/` — one folder per run, read-only: `report.html`, `export.log`, `artifacts/`, `run.json`.
- `.claude/worktrees/q0001/` — ignored. The agent's worktree on branch `worktree-q0001`: a sparse checkout of the whole repository except `.hermetic/`, plus its own workspace and runs, plus a `workspace` link to `.hermetic/workspaces/Q0001`.

You run `hermetic new` and `hermetic agent` yourself; the researcher does not need to.

Lifecycle of a question:

1. `hermetic new "Title" [--parent Q000N]... <<'EOF' … EOF` — on `main`, with a clean tree. Assigns the next ID, renders the workspace, commits `hermetic: new workspace Q000N`, prints the ID.
2. `hermetic agent Q000N [--name NAME]` — you run it from the repo root, in the background (see **Starting an agent**). It creates the worktree and branch from the current `HEAD`, then execs a Claude Code session named `Q000N · <title>` with Remote Control, whose first message tells the agent to read `workspace/CLAUDE.md`. The researcher can follow and steer it from claude.ai or the mobile app. It is long-running; the researcher manages and stops it.
3. The agent runs `hermetic nb start` (a live marimo kernel, scratch database, artifacts in a temp folder it prints as `Artifacts:`), builds the notebook cell by cell with `hermetic nb append`/`replace`/…, checks it with `hermetic nb check`, stops it with `hermetic nb stop`, commits, `hermetic run` (executes the committed notebook in a fresh database `run_q000n_<run>`, records `run.json` from ClickHouse's `system.query_log`, makes the folder read-only), commits the run folder, and `hermetic finish` (checks that the tree is clean and the latest run succeeded, was not forced, and matches the notebook; commits `hermetic: finish Q000N` with `Run: Q000N/<run>`).
4. The researcher, with you, reviews. Then either `git merge worktree-q000n` into `main`, or `hermetic agent Q000N --resume` (continues the same conversation; without `--resume` it refuses because the worktree exists), and the agent finishes again.

`hermetic ps` lists the questions with their state, live notebook URL and latest run (`-a` for all). `hermetic nb open Q000N` opens a running notebook in the browser. `hermetic doctor` checks that agents can work here (tools, ClickHouse access, `system.query_log`, database writes).

Things to know:

- **The agent sees the repository as it was when its worktree was created.** Its branch starts at `main`'s `HEAD` at `hermetic agent` time. Commit every update to the root `CLAUDE.md` (and the files it points to) that the question needs before starting the agent. Later changes to `main` don't reach a running agent unless its branch is updated.
- **The agent cannot see other workspaces or runs**, parents included: `--parent` is only a label in the brief. Whatever it needs from earlier work must be in the root `CLAUDE.md` (or a file it points to), or in the brief itself. To reuse tables from an accepted run, name its database (`run_q0001_r7f3a2`) in the recorded finding and in the brief.
- Agents run only `nb …`, `run` and `finish` in their worktree. `new`, `agent`, `doctor` and `ps` are yours, from the main checkout.
- `hermetic new` and `hermetic run` refuse a dirty tree. Commit or stash first.
- hermetic never merges, never accepts, never deletes. It does not clean up `scratch_*` or `run_*` databases. Never drop a database of an accepted run, and drop nothing without the researcher's word.
- `hermetic agent` refuses to start without `HERMETIC_CLICKHOUSE_USER` set. If queries fail with connection errors, ClickHouse (or the researcher's connection to it) is down: tell the researcher.

## Writing a brief

The brief is the question content on stdin; the template adds the role, the workflow and the rules. A good brief:

- States the question in one or two sentences, then what output answers it (a table, a figure, a list of mismatches) and what is out of scope.
- Uses the terms defined in the root `CLAUDE.md` (or the files it points to) by name rather than restating them, and names the source tables fully qualified (`database.table`).
- Says how to scale: develop on a small slice (an hour, a range of IDs), then run in full.
- Names the accepted findings and run databases it builds on.
- Is small enough to answer in one session. Split large tasks into several questions.

Draft it with the researcher, agree on it, then create the workspace:

```bash
hermetic new "What is …?" <<'EOF'
…brief…
EOF
```

Then start its agent (see **Starting an agent**) and tell the researcher the ID, the session name to look for in Remote Control, and the tmux session.

## Starting an agent

Before starting one, run `hermetic doctor` from a fresh interactive shell, so it uses the researcher's current credentials (your Bash tool keeps the environment from session start): `$SHELL -i -c 'hermetic doctor'`. Every line must be `ok`. A connection error means ClickHouse is unreachable; an authentication error means the credentials are wrong; a failing query-log check means the server does not log queries (`<query_log>` in its config). Tell the researcher and don't start the agent until it is fixed.

Claude Code needs a terminal: under plain `nohup` it runs one non-interactive turn and exits. Start the agent in a detached tmux session named after the question, through a fresh interactive shell so it picks up the researcher's current shell configuration:

```bash
tmux new-session -d -s q000n -c "$(git rev-parse --show-toplevel)" "$SHELL -i -c 'hermetic agent Q000N'"
```

After a few seconds, check it is up (`tmux has-session -t q000n`, `tmux capture-pane -p -t q000n`, `git worktree list`). The agent runs in auto mode with its tools allowed (hermetic sets this), so it needs no approvals. The researcher follows and steers it through Remote Control, or with `tmux attach -t q000n`. Never stop or kill an agent yourself: the researcher manages running agents. To resume, kill nothing; once its tmux session is gone, start a new one the same way with `hermetic agent Q000N --resume`, and give the researcher the message to send to the agent (a resumed session gets no message of its own).

## Reviewing a handover

When the researcher says an agent finished (or asks you to look at `Q000N`), check, from the main checkout and without changing anything:

1. **The branch touches only its own question.** `git diff --stat main...worktree-q000n` must list only `.hermetic/workspaces/Q000N/` and `.hermetic/runs/Q000N/`. Anything else (an edited root `CLAUDE.md`, a template change) is a problem to report, not merge.
2. **The finish commit names a run.** `git log -1 --format=%B worktree-q000n` gives `Run: Q000N/<run>`.
3. **The run is sound.** In `git show worktree-q000n:.hermetic/runs/Q000N/<run>/run.json` (or the worktree's copy): `status` is `success`, `forced` is `false`, `commit` is on the branch, `tables_read` holds only the expected source tables (and run databases named in findings), no query in `queries` has an exception that matters, `tables_created` row counts are plausible.
4. **The files match their hashes.** For every entry of `files`, compare with `shasum -a 256` of the file in the run folder.
5. **The answer holds.** Read the Summary in `report.html` and the artifacts (`summary.json`). Check the numbers against the question, the definitions in the root `CLAUDE.md`, and earlier findings; look for assumptions the agent noted and **Open questions**.

Report to the researcher: the run reference, the key numbers, what you checked, and anything wrong or doubtful. Recommend merge, resume (with what to ask the agent) or reject, and wait for their word.

## After the researcher decides

- **Merge**: `git merge worktree-q000n` on `main`, only when they say so.
- **Resume**: run `hermetic agent Q000N --resume` as in **Starting an agent**, and give the researcher the message to send to the agent.
- **Accept**: record the finding where the root `CLAUDE.md` keeps accepted findings: cite the run (`Q000N/<run>`), state the result and its scope, and name the run database if later questions should reuse its tables. Update anything else the result settles. Commit on `main`. The researcher decides what is accepted; never accept on your own judgment.
- **Reject**: note why if it is worth keeping; leave the branch and run as they are (failed and rejected runs are kept, not deleted).
- **Clean up** (`git worktree remove`, deleting a `worktree-*` branch, dropping a database) only when the researcher asks. After the worktree is removed the agent cannot be resumed.

## Rules

- Never cite a number that does not come from a run, and always give the run reference.
- Never run `hermetic run --force`, and never modify anything in `.hermetic/runs/`.
- Never edit an agent's worktree or branch while its agent may be running.
- In Markdown, never hard-wrap text.

#!/bin/sh
# Agent container entry point (docs/DESIGN.md section 9).
#
# Starts Claude Code in the detached tmux session "hermetic" in /workspace.
# "set -m" puts Claude Code in its own process group in the foreground of the
# pane, so tmux's #{pane_current_command} reports "claude" while it runs and
# "bash" once it has exited and the pane has fallen back to a shell.
# The container's main process is "sleep infinity", so the container lives on
# independently of Claude Code.
set -eu

tmux new-session -d -s hermetic -c /workspace \
    bash -lc 'set -m; claude --dangerously-skip-permissions --remote-control="hermetic_${HERMETIC_TASK:-agent}"; exec bash'

exec sleep infinity

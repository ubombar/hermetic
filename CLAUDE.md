# Hermetic: rules for coding agents

Hermetic is being redesigned. The agent no longer runs in a container: exploration happens in Claude Code on the researcher's machine, and only the execution that produces published artifacts runs in a container.

| Location | Contents |
|---|---|
| `docs/` | The new specification (in progress). |
| `docs/archive/container-agent/` | The retired design (agent inside a container). Reference only; do not implement from it. |
| Branch `archive/container-agent` | The retired code (phases 1 and 2 implemented and reviewed, container image). Parts may be reused when the new design says so. |

The retired design was abandoned because Claude Code's Remote Control needs a full login, and a login cannot be shared between concurrently running containers (refresh tokens rotate).

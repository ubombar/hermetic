"""`hermetic nb`: the live notebook of a workspace (SPEC 3.10).

Shared foundation, used by every `nb` command:

- `lock`: `notebook.lock`, the record of a running notebook kernel, next to the notebook.
- `kernel`: sending code-mode scripts to the kernel (`marimo pair execute`) and reading cells.
- `result`: turning a cell's state into the text block the agent reads.
"""

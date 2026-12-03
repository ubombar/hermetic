"""Entry point of the task. `hermetic run` executes this file in a clean environment.

Read inputs at their declared paths (under .tasks/ or .docs/) and write every output to the
directory named by HERMETIC_OUT_DIR (default: out/, which git ignores).
"""

import os
from pathlib import Path


def main() -> None:
    out_dir = Path(os.environ.get("HERMETIC_OUT_DIR", "out"))
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "hello.txt").write_text("Hello from Hermetic. Replace this placeholder.\n")


if __name__ == "__main__":
    main()

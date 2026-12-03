"""Entry point of the submission. Hermetic runs this file with `python main.py`.

Write every result to the directory named by HERMETIC_OUT_DIR, never to a fixed path,
and declare each output in manifest.yml.
"""

import os
from pathlib import Path


def main() -> None:
    out_dir = Path(os.environ["HERMETIC_OUT_DIR"])
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "placeholder.txt").write_text(
        "Placeholder output of task __TASK__. Replace it with real results.\n"
    )


if __name__ == "__main__":
    main()

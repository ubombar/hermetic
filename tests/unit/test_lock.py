"""lock.py: exclusive project lock with flock (SR-8)."""

import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from hermetic.errors import HermeticError
from hermetic.lock import project_lock
from hermetic.paths import Project

_HOLDER = textwrap.dedent(
    """
    import fcntl, os, sys
    fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o644)
    fcntl.flock(fd, fcntl.LOCK_EX)
    print("locked", flush=True)
    sys.stdin.read()
    """
)
_PROBE = textwrap.dedent(
    """
    import fcntl, os, sys
    fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit(1)
    sys.exit(0)
    """
)


def _probe(lock: Path) -> int:
    return subprocess.run([sys.executable, "-c", _PROBE, str(lock)], check=False).returncode


def test_sr8_lock_excludes_other_processes(project: Project) -> None:
    with project_lock(project):
        assert project.lock_file.is_file()
        assert _probe(project.lock_file) == 1
    assert _probe(project.lock_file) == 0


def _start_holder(project: Project) -> subprocess.Popen[str]:
    holder = subprocess.Popen(
        [sys.executable, "-c", _HOLDER, str(project.lock_file)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    assert holder.stdout is not None
    assert holder.stdout.readline().strip() == "locked"
    return holder


def test_sr8_lock_waits_for_other_process(project: Project) -> None:
    holder = _start_holder(project)
    try:
        with (
            pytest.raises(HermeticError, match="another hermetic command"),
            project_lock(project, blocking=False),
        ):
            pass

        def release_later() -> None:
            time.sleep(0.3)
            assert holder.stdin is not None
            holder.stdin.close()

        start = time.monotonic()
        threading.Thread(target=release_later).start()
        with project_lock(project):
            assert time.monotonic() - start >= 0.25
    finally:
        holder.wait(timeout=10)


def test_sr8_lock_released_on_exception(project: Project) -> None:
    with pytest.raises(RuntimeError), project_lock(project):
        raise RuntimeError("boom")
    assert _probe(project.lock_file) == 0


def test_sr8_lock_released_when_holder_dies(project: Project) -> None:
    holder = _start_holder(project)
    holder.kill()
    holder.wait(timeout=10)
    with project_lock(project, blocking=False):
        pass


def test_sr8_lock_refuses_symlinked_lock_file(project: Project, tmp_path: Path) -> None:
    """SR-4: the lock file is never opened through a symlink."""
    (tmp_path / "elsewhere").write_text("")
    project.lock_file.symlink_to(tmp_path / "elsewhere")
    with pytest.raises(HermeticError), project_lock(project):
        pass

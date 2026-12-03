"""The project lock on `.hermetic/lock` (README 4.6, SR-8)."""

import contextlib
import fcntl
import os
from collections.abc import Iterator

from hermetic.errors import HermeticError
from hermetic.paths import Project


@contextlib.contextmanager
def project_lock(project: Project, *, blocking: bool = True) -> Iterator[None]:
    """Hold an exclusive `flock` on the project's lock file for the duration of the block.

    With `blocking=False`, raise instead of waiting if another process holds the lock.
    The lock is released automatically if the process dies. It is not re-entrant: taking it
    again in the same process while it is held blocks forever (or raises with
    `blocking=False`), because each call opens its own file descriptor.
    """
    path = project.lock_file
    try:
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o644)
    except OSError as e:
        raise HermeticError(f"cannot open lock file {path}: {e.strerror}") from e
    try:
        flags = fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB)
        try:
            fcntl.flock(fd, flags)
        except BlockingIOError as e:
            raise HermeticError(
                "another hermetic command holds the project lock",
                hint="wait for it to finish and try again",
            ) from e
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)

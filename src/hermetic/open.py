"""`hermetic open`: find the notebook the agent is exploring (SPEC 3.6)."""

import os
from pathlib import Path

from hermetic import git
from hermetic.errors import HermeticError
from hermetic.explore import read_server
from hermetic.repo import workspace_id


def _alive(pid: int) -> bool:
    if pid <= 0:  # os.kill(0, ...) would signal our own process group
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def running(ws: str) -> dict | None:
    """The record of a live `hermetic explore <ID>` server, of any repository."""
    record = read_server(ws)
    if record is None or not _alive(int(record.get("pid", 0))):
        return None
    return record


def find(cwd: Path, ws: str) -> dict:
    """The record of the running `hermetic explore <ID>` server of this repository."""
    ws = workspace_id(ws)
    common = git.common_dir(cwd)
    record = running(ws)
    if record is None:
        raise HermeticError(
            f"no explore server is running for {ws}: "
            f"the agent starts it with `hermetic explore {ws}`"
        )
    if Path(record["git_common_dir"]) != common:
        raise HermeticError(
            f"the explore server for {ws} belongs to another repository "
            f"({record['notebook']}): run `hermetic open` there"
        )
    return record

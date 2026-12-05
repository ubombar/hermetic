"""`hermetic open`: find the notebook the agent is exploring (SPEC 3.6)."""

from pathlib import Path

from hermetic import git
from hermetic.errors import HermeticError
from hermetic.explore import running
from hermetic.repo import workspace_id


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

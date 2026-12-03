import json
import os

from conftest import fake_task

from hermetic.config import Config
from hermetic.project import Project
from hermetic.settings import build_settings, rule_path, write_settings


def test_rule_path_double_slash_fr_ag_3():
    assert rule_path("/Users/me/proj") == "//Users/me/proj"


def test_settings_exact_json_fr_ag_3(project):
    """FR-AG-3 / DESIGN 5: the generated JSON matches exactly, with a deny rule per other task."""
    for name in ("alpha", "mine", "zeta"):
        fake_task(project, name)
    config = Config(model="m", allowed_domains=["pypi.org", "data.example"])
    write_settings(project, "mine", config)

    h = "/" + os.path.realpath(project.root / ".hermetic")
    w = h + "/tasks/mine/workspace"
    r = "/" + os.path.realpath(project.root)
    assert h.startswith("//") and not h.startswith("///")
    expected = {
        "sandbox": {
            "enabled": True,
            "failIfUnavailable": True,
            "autoAllowBashIfSandboxed": True,
            "allowUnsandboxedCommands": False,
            "excludedCommands": ["hermetic run:*", "hermetic fail:*"],
            "network": {"allowedDomains": ["pypi.org", "data.example"]},
        },
        "permissions": {
            "defaultMode": "acceptEdits",
            "allow": [
                f"Read({h}/tasks/**)",
                f"Read({h}/docs/**)",
                "Bash(hermetic run:*)",
                "Bash(hermetic fail:*)",
                "Bash(hermetic status:*)",
            ],
            "deny": [
                f"Edit({w}/.claude/**)",
                f"Edit({w}/.tasks/**)",
                f"Edit({w}/.docs/**)",
                f"Edit({h}/docs/**)",
                f"Edit({r}/CLAUDE.md)",
                f"Edit({r}/.hermetic.yml)",
                f"Edit({h}/COORDINATOR.md)",
                f"Edit({h}/lock)",
                f"Edit({h}/tasks/alpha/**)",
                f"Edit({h}/tasks/zeta/**)",
                f"Edit({h}/tasks/mine/meta.yml)",
                f"Edit({h}/tasks/mine/claude-settings.json)",
                f"Edit({h}/tasks/mine/code/**)",
                f"Edit({h}/tasks/mine/artifacts/**)",
                f"Edit({h}/tasks/mine/run.log)",
            ],
        },
    }
    assert json.loads(project.settings_file("mine").read_text()) == expected
    assert build_settings(project, "mine", config) == expected
    # Never deny the whole tasks folder: the workspace is inside it (DESIGN 5).
    assert f"Edit({h}/tasks/**)" not in expected["permissions"]["deny"]


def test_settings_use_realpath(project, tmp_path):
    """Rules use the real path even when the project is reached through a symlink."""
    fake_task(project, "mine")
    alias = tmp_path / "alias"
    alias.symlink_to(project.root)
    settings = build_settings(Project(alias), "mine", Config())
    h = "/" + os.path.realpath(project.root / ".hermetic")
    assert settings["permissions"]["allow"][0] == f"Read({h}/tasks/**)"

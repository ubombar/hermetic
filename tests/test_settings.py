import json

import pytest
from conftest import fake_task

from hermetic.errors import HermeticError
from hermetic.project import Project
from hermetic.settings import build_settings, task_env, write_settings


def _expected_env(project, task):
    return {
        "HERMETIC_TASK": task,
        "HERMETIC_ROOT": str(project.root),
        "HERMETIC_DB": f"test__{task}",
    }


def test_settings_file_is_workspace_claude_settings_fr_ag_3(project):
    assert project.settings_file("mine") == project.workspace("mine") / ".claude" / "settings.json"


def test_write_settings_env_only_fr_ag_3(project):
    """FR-AG-3: a new file holds only the task's env block."""
    fake_task(project, "mine")
    write_settings(project, "mine")
    data = json.loads(project.settings_file("mine").read_text())
    assert data == {"env": _expected_env(project, "mine")}
    assert task_env(project, "mine") == _expected_env(project, "mine")


def test_write_settings_keeps_other_keys_fr_ag_3(project):
    """FR-AG-3: other keys and other env variables are kept; Hermetic's are overwritten."""
    fake_task(project, "mine")
    path = project.settings_file("mine")
    path.parent.mkdir(parents=True)
    path.write_text(
        json.dumps(
            {"permissions": {"allow": ["Bash(ls)"]}, "env": {"FOO": "1", "HERMETIC_DB": "x"}}
        )
    )
    write_settings(project, "mine")
    data = json.loads(path.read_text())
    assert data["permissions"] == {"allow": ["Bash(ls)"]}
    assert data["env"] == {"FOO": "1", **_expected_env(project, "mine")}


@pytest.mark.parametrize("text", ["{", "[]"])
def test_write_settings_refuses_bad_file(project, text):
    fake_task(project, "mine")
    path = project.settings_file("mine")
    path.parent.mkdir(parents=True)
    path.write_text(text)
    with pytest.raises(HermeticError):
        write_settings(project, "mine")


def test_build_settings_replaces_non_dict_env(project):
    assert build_settings(project, "t", {"env": "nonsense"})["env"] == _expected_env(project, "t")


def test_root_is_project_root_as_given(project, tmp_path):
    alias = tmp_path / "alias"
    alias.symlink_to(project.root)
    assert task_env(Project(alias), "t")["HERMETIC_ROOT"] == str(alias)

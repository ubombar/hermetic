"""Shared fixtures for unit tests."""

from pathlib import Path

import pytest

from hermetic.paths import Project
from hermetic.tasks import init_project


@pytest.fixture
def project(tmp_path: Path) -> Project:
    """An initialised project in a temporary directory."""
    init_project(tmp_path)
    return Project(tmp_path)


@pytest.fixture
def in_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Run the test with the temporary directory as the current directory."""
    monkeypatch.chdir(tmp_path)
    return tmp_path

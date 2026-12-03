"""manifest.py: validation of manifest.yml (README 4.8, SR-3)."""

from pathlib import Path

import pytest

from hermetic.errors import HermeticError
from hermetic.manifest import Manifest, Output, load, parse_text, validate

README_EXAMPLE = """\
description: Median RTT per country from the March campaign.
methodology: >
  Aggregates the cleaned ping measurements per destination country and
  reports median and IQR of RTT.
inputs:
  - tasks/rtt_study/artifacts/v2/ping_cleaned.parquet
  - docs/data_collection.md
outputs:
  - rtt_by_country.parquet
  - figures/
"""


def _base(**changes: object) -> dict[str, object]:
    data: dict[str, object] = {"description": "d", "methodology": "m", "outputs": ["a.txt"]}
    data.update(changes)
    return {k: v for k, v in data.items() if v is not ...}


def test_readme_example_is_valid() -> None:
    manifest, problems = parse_text(README_EXAMPLE)
    assert problems == []
    assert manifest == Manifest(
        description="Median RTT per country from the March campaign.",
        methodology="Aggregates the cleaned ping measurements per destination country and "
        "reports median and IQR of RTT.",
        inputs=("tasks/rtt_study/artifacts/v2/ping_cleaned.parquet", "docs/data_collection.md"),
        outputs=(Output("rtt_by_country.parquet", False), Output("figures", True)),
    )
    assert [str(o) for o in manifest.outputs] == ["rtt_by_country.parquet", "figures/"]


def test_inputs_optional_and_directory_inputs_normalised() -> None:
    manifest, _ = validate(_base())
    assert manifest is not None and manifest.inputs == ()
    manifest, _ = validate(_base(inputs=None))
    assert manifest is not None and manifest.inputs == ()
    manifest, _ = validate(_base(inputs=["docs/"]))
    assert manifest is not None and manifest.inputs == ("docs",)


@pytest.mark.parametrize(
    ("data", "fragment"),
    [
        (None, "mapping"),
        ([], "mapping"),
        (_base(description=...), "'description' is required"),
        (_base(description=""), "non-empty"),
        (_base(methodology=...), "'methodology' is required"),
        (_base(methodology=["x"]), "non-empty string"),
        (_base(outputs=...), "'outputs' is required"),
        (_base(outputs=[]), "at least one"),
        (_base(outputs="a.txt"), "list"),
        (_base(inputs="docs"), "list"),
        (_base(extra=1), "unknown key"),
        (_base(outputs=["a", "a"]), "twice"),
        (_base(inputs=["d", "d/"]), "twice"),
        (_base(outputs=["figs/", "figs/a.png"]), "overlaps"),
        (_base(outputs=["a", "a/b"]), "overlaps"),
        (_base(outputs=[3]), "string"),
    ],
)
def test_invalid_manifests(data: object, fragment: str) -> None:
    manifest, problems = validate(data)
    assert manifest is None
    assert any(fragment in p for p in problems), problems


@pytest.mark.parametrize(
    "path", ["../x", "/etc/passwd", "a/../../b", "a//b", "./a", "", "a/./b", ".."]
)
def test_sr3_path_traversal_refused_in_inputs_and_outputs(path: str) -> None:
    for key in ("inputs", "outputs"):
        manifest, problems = validate(_base(**{key: [path]}))
        assert manifest is None, (key, path)
        assert any(key in p for p in problems)


def test_all_problems_reported_together() -> None:
    _, problems = validate({"description": "", "outputs": ["/abs"], "x": 1})
    assert len(problems) >= 4


def test_invalid_yaml() -> None:
    manifest, problems = parse_text("outputs: [unclosed\n")
    assert manifest is None and "not valid YAML" in problems[0]


def test_load_raises_with_problems(tmp_path: Path) -> None:
    (tmp_path / "manifest.yml").write_text(README_EXAMPLE)
    assert load(tmp_path / "manifest.yml").description.startswith("Median")
    (tmp_path / "bad.yml").write_text("description: x\n")
    with pytest.raises(HermeticError, match="methodology") as e:
        load(tmp_path / "bad.yml")
    assert e.value.hint


def test_sr4_load_refuses_symlinked_manifest(tmp_path: Path) -> None:
    (tmp_path / "real.yml").write_text(README_EXAMPLE)
    (tmp_path / "manifest.yml").symlink_to(tmp_path / "real.yml")
    with pytest.raises(HermeticError):
        load(tmp_path / "manifest.yml")


@pytest.mark.parametrize("path", ["a:b", "x,y", "line\nbreak"])
def test_sr3_manifest_paths_with_separators_or_control_chars_refused(path: str) -> None:
    for key in ("inputs", "outputs"):
        manifest, _ = validate(_base(**{key: [path]}))
        assert manifest is None

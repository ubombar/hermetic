import pytest

from hermetic.errors import HermeticError
from hermetic.manifest import Input, Output, parse_manifest

BASE = "description: d\nmethodology: m\n"


def test_readme_example_fr_run_2():
    m = parse_manifest(
        BASE + "inputs:\n  - .tasks/ping_cleaning/artifacts/ping_cleaned.parquet\n"
        "  - .docs/data_collection.md\noutputs:\n  - rtt_by_country.parquet\n  - figures/\n"
    )
    assert m.description == "d" and m.methodology == "m"
    assert m.inputs == [
        Input(
            ".tasks/ping_cleaning/artifacts/ping_cleaned.parquet",
            "task",
            "ping_cleaning",
            "artifacts/ping_cleaned.parquet",
        ),
        Input(".docs/data_collection.md", "docs", None, "data_collection.md"),
    ]
    assert m.outputs == [Output("rtt_by_country.parquet", False), Output("figures", True)]


def test_inputs_optional_fr_run_2():
    assert parse_manifest(BASE + "outputs: [a]\n").inputs == []


@pytest.mark.parametrize(
    "text",
    [
        "methodology: m\noutputs: [a]\n",
        "description: d\noutputs: [a]\n",
        "description: ''\nmethodology: m\noutputs: [a]\n",
        BASE,
        BASE + "outputs: []\n",
        BASE + "outputs: a\n",
        BASE + "outputs: [a]\nextra: 1\n",
        "- a\n",
        "description: [\n",
    ],
)
def test_invalid_manifests_fr_run_2(text):
    with pytest.raises(HermeticError):
        parse_manifest(text)


@pytest.mark.parametrize(
    "path",
    [
        "/etc/passwd",
        "../x",
        ".tasks/demo/../../x",
        "data/x.csv",
        ".docs",
        ".docs/",
        ".tasks/demo",
        ".tasks/Bad/x",
        ".tasks/demo//x",
    ],
)
def test_invalid_inputs_sr_1(path):
    with pytest.raises(HermeticError):
        parse_manifest(BASE + f"inputs: ['{path}']\noutputs: [a]\n")


@pytest.mark.parametrize("path", ["/abs", "../x", "a/../b", "a//b", ""])
def test_invalid_outputs_sr_1(path):
    with pytest.raises(HermeticError):
        parse_manifest(BASE + f"outputs: ['{path}']\n")


def test_overlapping_paths_refused():
    with pytest.raises(HermeticError, match="overlap"):
        parse_manifest(BASE + "outputs: [figures/, figures/a.png]\n")
    with pytest.raises(HermeticError, match="overlap"):
        parse_manifest(BASE + "inputs: [.docs/a, .docs/a/b]\noutputs: [x]\n")
    with pytest.raises(HermeticError, match="overlap"):
        parse_manifest(BASE + "outputs: [a, a]\n")

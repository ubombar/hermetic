import re

import pytest

from hermetic.errors import HermeticError
from hermetic.meta import Meta, check_transition, now_utc, parse_meta, read_meta, write_meta


def test_roundtrip_omits_unset_fields(tmp_path):
    meta = Meta(task="demo", created="2026-12-03T00:00:00Z")
    write_meta(tmp_path / "meta.yml", meta)
    text = (tmp_path / "meta.yml").read_text()
    assert "shared" not in text and "run" not in text
    assert read_meta(tmp_path / "meta.yml") == meta


def test_now_utc_is_iso8601_utc():
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", now_utc())


@pytest.mark.parametrize(
    ("status", "command", "ok"),
    [
        ("working", "run", True),
        ("ready", "run", True),
        ("failed", "run", False),
        ("accepted", "run", False),
        ("rejected", "run", False),
        ("working", "fail", True),
        ("ready", "fail", True),
        ("accepted", "fail", False),
        ("working", "accept", False),
        ("ready", "accept", True),
        ("ready", "reject", True),
        ("working", "reject", False),
        ("accepted", "share", True),
        ("ready", "share", False),
        ("rejected", "unshare", False),
        ("working", "start", True),
        ("failed", "start", False),
    ],
)
def test_transitions(status, command, ok):
    meta = Meta(task="t", created="c", status=status)
    if ok:
        check_transition(meta, command)
    else:
        with pytest.raises(HermeticError):
            check_transition(meta, command)


def test_damaged_meta():
    with pytest.raises(HermeticError):
        parse_meta("- x\n")
    with pytest.raises(HermeticError):
        parse_meta("task: t\ncreated: c\nstatus: odd\n")

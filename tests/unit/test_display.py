"""display.safe: agent-derived text cannot inject terminal escapes."""

import pytest

from hermetic.display import safe


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("plain text: ok, 1.0", "plain text: ok, 1.0"),
        ("\x1b]0;x\x07\x1b[2J", "?]0;x??[2J"),
        ("a\nb\rc\td", "a?b?c?d"),
        ("\x7f\x85\x9b31m", "???31m"),
        ("ünïcødé ✓", "ünïcødé ✓"),
        ("\u202eevil", "?evil"),
    ],
)
def test_safe(raw: str, expected: str) -> None:
    assert safe(raw) == expected


def test_multiline_keeps_newlines_only() -> None:
    assert safe("a\nb\x1b", multiline=True) == "a\nb?"

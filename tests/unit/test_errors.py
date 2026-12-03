"""errors.py: HermeticError carries a message and an optional hint (NFR-5)."""

from hermetic.errors import HermeticError


def test_message_and_hint() -> None:
    e = HermeticError("it broke", hint="do this")
    assert str(e) == "it broke"
    assert e.message == "it broke"
    assert e.hint == "do this"


def test_hint_optional() -> None:
    assert HermeticError("x").hint is None

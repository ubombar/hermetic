"""Making agent-derived text safe to print to the researcher's terminal."""


def safe(text: object, *, multiline: bool = False) -> str:
    """Replace every non-printable character (C0/C1 controls, escapes, ...) with '?'.

    This prevents terminal escape injection from agent-controlled strings such as manifest
    descriptions, file names and git error output. With `multiline`, newlines are kept.
    """
    return "".join(
        c if (c.isprintable() and not 0x7F <= ord(c) <= 0x9F) or (multiline and c == "\n") else "?"
        for c in str(text)
    )

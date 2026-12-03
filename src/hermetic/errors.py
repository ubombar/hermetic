"""The single exception type raised by Hermetic modules."""


class HermeticError(Exception):
    """An error to report to the user: what went wrong, and optionally what to do next."""

    def __init__(self, message: str, hint: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint

    def __str__(self) -> str:
        return self.message

"""The single error type of Hermetic."""


class HermeticError(Exception):
    """An error with a message saying what went wrong and an optional hint saying what to do."""

    def __init__(self, message: str, hint: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint

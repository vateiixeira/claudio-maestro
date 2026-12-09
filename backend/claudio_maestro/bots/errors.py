"""The error every bot operation raises: a stable `code`, a message in Portuguese."""


class BotError(Exception):
    """A refusal with a machine-readable `code` (`invalid_argument`, `bot_not_found`, ...).

    `message` is what the person or the agent reads; `data` carries the facts behind the refusal.
    """

    def __init__(self, code: str, message: str, data: dict | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data or {}

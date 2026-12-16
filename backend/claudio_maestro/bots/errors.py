"""The error every bot operation raises: a stable `code`, a message in Portuguese."""


# The code of the refusal of `BotService.write_tidied_memory` when the MEMORY.md is not what the tidy-up read.
MEMORY_CHANGED = "bot_memory_changed"


class BotError(Exception):
    """A refusal with a machine-readable `code` (`invalid_argument`, `bot_not_found`, ...).

    `message` is what the person or the agent reads; `data` carries the facts behind the refusal.
    """

    def __init__(self, code: str, message: str, data: dict | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data or {}

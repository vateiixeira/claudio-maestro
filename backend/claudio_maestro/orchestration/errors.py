"""The error every orchestration operation raises: a stable `code`, a message for the agent."""


class OrchestrationError(Exception):
    """A refusal with a machine-readable `code` (`lifecycle_conflict`, `run_not_found`, ...).

    `message` is what the agent reads; `data` carries the facts behind the refusal.
    """

    def __init__(self, code: str, message: str, data: dict | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data or {}

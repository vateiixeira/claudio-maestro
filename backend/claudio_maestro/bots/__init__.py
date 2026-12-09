"""Bots: long-lived agents with a home folder, a soul and a memory, ported from the Orca."""

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from claudio_maestro.bots.service import BotService

__all__ = ["BotService"]


def __getattr__(name: str) -> Any:
    # The service pulls in the sessions; the `maestro` command imports the light modules of this
    # package (texts, errors) and must not pay for them.
    if name == "BotService":
        from claudio_maestro.bots.service import BotService

        return BotService
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

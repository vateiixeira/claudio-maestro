"""The routines of the bots in the minute of the scheduler: the Look around and, later, the tidy-up (milestone 51).

The `RoutinesRunner` is what the engine of the automations ticks (`engine.sweep`) and the app feeds with the events
of the sessions. Each routine has `tick(now)`, `on_session_event(envelope)` and `aclose()`. One tick at a time; what
one routine raises is logged and the other still ticks.
"""

import logging
from typing import Any, Protocol

logger = logging.getLogger(__name__)


class Routine(Protocol):
    async def tick(self, now: int) -> None: ...

    def on_session_event(self, envelope: dict) -> None: ...

    async def aclose(self) -> None: ...


class RoutinesRunner:
    def __init__(self, look: Any, tidy: Any | None = None) -> None:
        self.look = look
        self.tidy = tidy
        self._ticking = False

    def _routines(self) -> list[Any]:
        return [routine for routine in (self.look, self.tidy) if routine is not None]

    async def tick(self, now: int) -> None:
        """`now` in ms. A tick asked for while another is in is dropped: the next minute comes anyway."""
        if self._ticking:
            return
        self._ticking = True
        try:
            for routine in self._routines():
                try:
                    await routine.tick(now)
                except Exception:
                    logger.exception("[routines] a rotina falhou no tick")
        finally:
            self._ticking = False

    def on_session_event(self, envelope: dict) -> None:
        """An event of a session, for the routines whose conversations it may be. Never raises."""
        for routine in self._routines():
            try:
                routine.on_session_event(envelope)
            except Exception:
                logger.exception("[routines] a rotina falhou ao tratar um evento")

    async def aclose(self) -> None:
        for routine in reversed(self._routines()):
            try:
                await routine.aclose()
            except Exception:
                logger.exception("[routines] a rotina falhou ao fechar")

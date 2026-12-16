"""Telling the screens that a run changed.

One `Changes` is shared by the pieces of the engine (the scheduler, the dispatcher, the recovery and the two runners):
each calls `notify()` right after it wrote a run (or ended a wait), and the screens read the lists again. The event
carries nothing (`automations.changed`, `data: {}`), so what matters is only that it comes after the write.

A pass of the scheduler groups what happens in it: between `holding()` and its end `notify()` only remembers, and the
pass tells once when it ends, however many runs it touched (three runs of one tick make one event, not three). What
the person asks for (a Run now, an edit) does not come through here: the service tells at once, one event each.

Called only on the event loop (the writes it follows are made in threads, but their callers come back to the loop
before they call), so no lock is needed.
"""

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager

logger = logging.getLogger(__name__)


class Changes:
    def __init__(self, emit: Callable[[], None] | None = None) -> None:
        self._emit = emit
        self._holding = 0
        self._pending = False

    def notify(self) -> None:
        """A run (or a wait) changed. Told now, or at the end of the pass that is holding."""
        if self._holding:
            self._pending = True
            return
        self._tell()

    @contextmanager
    def holding(self) -> Iterator[None]:
        """What happens inside is told once, when the outermost `holding` ends (and only if something changed)."""
        self._holding += 1
        try:
            yield
        finally:
            self._holding -= 1
            if not self._holding and self._pending:
                self._pending = False
                self._tell()

    def _tell(self) -> None:
        if self._emit is None:
            return
        try:
            self._emit()
        except Exception:
            logger.exception("[automations] could not tell the screens that the runs changed")

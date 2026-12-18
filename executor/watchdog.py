"""Notice when readings stop and say which state is safe without them."""

import time
from collections.abc import Callable

from greenhouse_common.messages import ACTUATORS
from greenhouse_common.ordering import SequenceGuard

# Real seconds without a new reading (60 ticks of the simulator).
READINGS_TIMEOUT = 30.0


class ReadingsWatchdog:
    """Trips when no new reading has arrived for READINGS_TIMEOUT seconds."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._order = SequenceGuard()
        self._last = clock()
        self._is_day: bool | None = None  # unknown until the first reading
        self.tripped = False

    def feed(self, run_id: str, seq: int, is_day: bool) -> tuple[bool, float | None]:
        """Take note of a reading. Returns whether it is new, and the seconds
        of silence it ends (None if the watchdog had not tripped).

        A reading that is not newer than the last one does not count: a
        gateway stuck on its last reading is as blind as a silent one.
        """
        if not self._order.accept(run_id, seq):
            return False, None
        now = self._clock()
        silence = now - self._last
        self._last = now
        self._is_day = is_day
        if not self.tripped:
            return True, None
        self.tripped = False
        return True, silence

    def check(self) -> bool:
        """Whether the watchdog trips now. True only once per silence."""
        if self.tripped or self._clock() - self._last < READINGS_TIMEOUT:
            return False
        self.tripped = True
        return True

    def must_be_off(self) -> list[str]:
        """The actuators that are off in the safe state.

        All of them, except that the heater keeps its state at night, or if
        it is not known to be day, so the plants do not freeze.
        """
        return [a for a in ACTUATORS if a != "heater" or self._is_day]

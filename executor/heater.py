"""Keep the heater from staying on without control (ADR-0011)."""

import math
import os
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Any

# Without readings, the heater is on for at most HEATER_MAX_ON seconds in a
# row, then off for HEATER_REST seconds.
HEATER_MAX_ON = 600.0
HEATER_REST = 1200.0


@dataclass(frozen=True)
class Durations:
    max_on: float
    rest: float


def heater_durations(env: Mapping[str, str] | None = None) -> Durations:
    """The durations of the cycle, from ``HEATER_MAX_ON_SECONDS`` and
    ``HEATER_REST_SECONDS`` if they are set (to try the cycle quickly)."""
    env = os.environ if env is None else env
    return Durations(
        max_on=_seconds(env, "HEATER_MAX_ON_SECONDS", HEATER_MAX_ON),
        rest=_seconds(env, "HEATER_REST_SECONDS", HEATER_REST),
    )


def _seconds(env: Mapping[str, str], name: str, default: float) -> float:
    """A positive, finite number of seconds: anything else would disable the
    failsafe (inf) or make the heater flap (0, negative, nan)."""
    raw = env.get(name)
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError:
        value = math.nan
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be a positive number of seconds, not {raw!r}")
    return value


class Phase(Enum):
    IDLE = "readings arrive"
    HEATING = "on, known"
    UNKNOWN = "maybe on"
    RESTING = "off for a while"
    OFF = "off until readings are back"


class HeaterGuard:
    """Switches the heater off when it is too hot or on for too long.

    - With readings: above the alarm maximum of the reading's day or night
      profile, the heater must be off.
    - Without readings: a heater that was on goes through cycles of
      ``max_on`` seconds on and ``rest`` seconds off. One whose state is not
      known is switched off after ``max_on`` and left off. It is never
      switched on unless it was known to be on.
    """

    def __init__(
        self,
        thresholds: Mapping[str, Any],
        durations: Durations,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._limits = thresholds["temperature"]
        self.durations = durations
        self._clock = clock
        self.overheated = False
        self.phase = Phase.IDLE
        self._until = 0.0

    def alarm_max(self, is_day: bool) -> float:
        maximum: float = self._limits["day" if is_day else "night"]["alarm"][1]
        return maximum

    def check_temperature(self, temperature: float, is_day: bool) -> bool | None:
        """Take note of a new reading. True when it just got too hot, False
        when it is just back at or below the maximum, else None."""
        hot = temperature > self.alarm_max(is_day)
        if hot == self.overheated:
            return None
        self.overheated = hot
        return hot

    def silence_started(self, heater_on: bool | None) -> None:
        """Readings stopped and the heater was left as it was."""
        if heater_on is False or self.overheated:
            # Never switched on without readings unless it was on, nor if
            # the last reading was too hot.
            self.phase = Phase.OFF
            return
        self.phase = Phase.HEATING if heater_on else Phase.UNKNOWN
        self._until = self._clock() + self.durations.max_on

    def silence_ended(self) -> None:
        self.phase = Phase.IDLE

    def tick(self) -> bool | None:
        """The heater command due now without readings: True for ON, False
        for OFF, None for nothing."""
        if self._clock() < self._until:
            return None
        if self.phase is Phase.HEATING:
            self.phase = Phase.RESTING
            self._until = self._clock() + self.durations.rest
            return False
        if self.phase is Phase.UNKNOWN:
            self.phase = Phase.OFF
            return False
        if self.phase is Phase.RESTING:
            self.phase = Phase.HEATING
            self._until = self._clock() + self.durations.max_on
            return True
        return None

    @property
    def must_be_off(self) -> bool:
        return self.overheated or self.phase in (Phase.RESTING, Phase.OFF)

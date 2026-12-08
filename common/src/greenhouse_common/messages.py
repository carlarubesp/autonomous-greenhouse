"""Contracts of the messages exchanged by the services.

Readings, actuator reports, diagnoses and plans travel as JSON over MQTT;
the monitor stores readings and actuator reports in Knowledge through its REST
API; actuator commands are plain-text MQTT payloads.
"""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field, field_serializer

ACTUATORS = (
    "heater",
    "fan",
    "sprinklers",
    "co2_injector",
    "water_pump",
    "acid_dosing",
    "base_dosing",
    "nutrient_dosing",
)

Trend = Literal["going up", "going down"]


def utc_now() -> datetime:
    """The current time, in UTC."""
    return datetime.now(UTC)


class Stamped(BaseModel):
    """Where a message comes from in time (ADR-0004).

    - ``run_id``: id of the run of the data source (a new one each time the
      simulator or gateway starts).
    - ``seq``: position of the reading in that run, from 0, never wrapping.
      Diagnoses and plans carry the ``seq`` of the reading they come from.
    - ``ts``: when the message was produced, with a time zone; serialized in
      UTC as ISO 8601 with a ``Z``.
    """

    run_id: str = Field(min_length=1)
    seq: int = Field(ge=0)
    ts: AwareDatetime

    @field_serializer("ts")
    def _ts_in_utc(self, ts: datetime) -> str:
        return ts.astimezone(UTC).isoformat().replace("+00:00", "Z")


class Reading(Stamped):
    """One sample of every sensor, published by the simulator each tick."""

    clock: int
    is_day: bool
    temperature: float
    relative_humidity: float
    soil_humidity: float
    co2: float
    ph: float
    conductivity: float


class ActuatorState(BaseModel):
    """The on/off state of every actuator."""

    heater: bool = False
    fan: bool = False
    sprinklers: bool = False
    co2_injector: bool = False
    water_pump: bool = False
    acid_dosing: bool = False
    base_dosing: bool = False
    nutrient_dosing: bool = False


class ActuatorReport(Stamped):
    """The real state of the actuators during a tick (ADR-0009).

    Published by the simulator (or hardware gateway) every tick, retained,
    with the stamp of that tick's reading and before it. The monitor stores
    it in Knowledge, the only place the planner and executor read it from.
    """

    actuators: ActuatorState


class ActuatorUpdate(BaseModel):
    """A partial change of actuator state: only the actuators given change."""

    heater: bool | None = None
    fan: bool | None = None
    sprinklers: bool | None = None
    co2_injector: bool | None = None
    water_pump: bool | None = None
    acid_dosing: bool | None = None
    base_dosing: bool | None = None
    nutrient_dosing: bool | None = None


class Diagnosis(Stamped):
    """What the analyzer found in the latest reading, sent to the planner."""

    clock: int
    is_day: bool
    reading: Reading
    alarm: bool
    symptoms: list[str]
    trends: dict[str, Trend]


class Plan(Stamped):
    """The desired actuator state, sent by the planner to the executor."""

    clock: int
    plan: ActuatorState
    reasons: list[str]


class ActuatorCommand(StrEnum):
    """Plain-text commands the simulator (or hardware gateway) understands."""

    HEATER_ON = "HEATER_ON"
    HEATER_OFF = "HEATER_OFF"
    FAN_ON = "FAN_ON"
    FAN_OFF = "FAN_OFF"
    SPRINKLERS_ON = "SPRINKLERS_ON"
    SPRINKLERS_OFF = "SPRINKLERS_OFF"
    CO2_ON = "CO2_ON"
    CO2_OFF = "CO2_OFF"
    WATER_PUMP_ON = "WATER_PUMP_ON"
    WATER_PUMP_OFF = "WATER_PUMP_OFF"
    ACID_DOSING_ON = "ACID_DOSING_ON"
    ACID_DOSING_OFF = "ACID_DOSING_OFF"
    BASE_DOSING_ON = "BASE_DOSING_ON"
    BASE_DOSING_OFF = "BASE_DOSING_OFF"
    NUTRIENT_ON = "NUTRIENT_ON"
    NUTRIENT_OFF = "NUTRIENT_OFF"


_COMMANDS: dict[str, tuple[ActuatorCommand, ActuatorCommand]] = {
    "heater": (ActuatorCommand.HEATER_ON, ActuatorCommand.HEATER_OFF),
    "fan": (ActuatorCommand.FAN_ON, ActuatorCommand.FAN_OFF),
    "sprinklers": (ActuatorCommand.SPRINKLERS_ON, ActuatorCommand.SPRINKLERS_OFF),
    "co2_injector": (ActuatorCommand.CO2_ON, ActuatorCommand.CO2_OFF),
    "water_pump": (ActuatorCommand.WATER_PUMP_ON, ActuatorCommand.WATER_PUMP_OFF),
    "acid_dosing": (ActuatorCommand.ACID_DOSING_ON, ActuatorCommand.ACID_DOSING_OFF),
    "base_dosing": (ActuatorCommand.BASE_DOSING_ON, ActuatorCommand.BASE_DOSING_OFF),
    "nutrient_dosing": (ActuatorCommand.NUTRIENT_ON, ActuatorCommand.NUTRIENT_OFF),
}


def command_for(actuator: str, on: bool) -> ActuatorCommand:
    """The command that turns ``actuator`` on or off. KeyError if unknown."""
    on_command, off_command = _COMMANDS[actuator]
    return on_command if on else off_command

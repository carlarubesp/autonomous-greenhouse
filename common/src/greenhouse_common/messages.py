"""Contracts of the messages exchanged by the services.

Readings, diagnoses and plans travel as JSON over MQTT; actuator state and
updates go through the Knowledge REST API; actuator commands are plain-text
MQTT payloads.
"""

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel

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


class Reading(BaseModel):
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


class Diagnosis(BaseModel):
    """What the analyzer found in the latest reading, sent to the planner."""

    clock: int
    is_day: bool
    reading: Reading
    alarm: bool
    symptoms: list[str]
    trends: dict[str, Trend]


class Plan(BaseModel):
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

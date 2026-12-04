import json
from typing import Any

import pytest
from pydantic import ValidationError

from greenhouse_common.messages import (
    ACTUATORS,
    ActuatorCommand,
    ActuatorState,
    ActuatorUpdate,
    Diagnosis,
    Plan,
    Reading,
    command_for,
)

READING: dict[str, Any] = {
    "clock": 12,
    "is_day": True,
    "temperature": 22.5,
    "relative_humidity": 70.0,
    "soil_humidity": 40.0,
    "co2": 800.0,
    "ph": 6.0,
    "conductivity": 2.0,
}

ALL_OFF = dict.fromkeys(ACTUATORS, False)


class TestReading:
    def test_round_trips_the_simulator_payload(self) -> None:
        reading = Reading.model_validate_json(json.dumps(READING))

        assert reading.model_dump() == READING

    def test_every_metric_is_required(self) -> None:
        incomplete = {k: v for k, v in READING.items() if k != "ph"}

        with pytest.raises(ValidationError):
            Reading.model_validate(incomplete)

    def test_rejects_a_non_numeric_metric(self) -> None:
        with pytest.raises(ValidationError):
            Reading.model_validate({**READING, "co2": "high"})


class TestActuators:
    def test_there_are_eight_actuators(self) -> None:
        assert ACTUATORS == (
            "heater",
            "fan",
            "sprinklers",
            "co2_injector",
            "water_pump",
            "acid_dosing",
            "base_dosing",
            "nutrient_dosing",
        )

    def test_state_defaults_to_everything_off(self) -> None:
        assert ActuatorState().model_dump() == ALL_OFF

    def test_update_keeps_only_the_given_actuators(self) -> None:
        update = ActuatorUpdate.model_validate({"fan": True})

        assert update.model_dump(exclude_none=True) == {"fan": True}


class TestDiagnosis:
    def test_bundles_reading_and_findings(self) -> None:
        diagnosis = Diagnosis(
            clock=12,
            is_day=True,
            reading=Reading.model_validate(READING),
            alarm=False,
            symptoms=["heating_risk"],
            trends={"co2": "going down"},
        )

        assert diagnosis.model_dump() == {
            "clock": 12,
            "is_day": True,
            "reading": READING,
            "alarm": False,
            "symptoms": ["heating_risk"],
            "trends": {"co2": "going down"},
        }

    def test_rejects_an_unknown_trend(self) -> None:
        with pytest.raises(ValidationError):
            Diagnosis(
                clock=12,
                is_day=True,
                reading=Reading.model_validate(READING),
                alarm=False,
                symptoms=[],
                trends={"co2": "sideways"},  # type: ignore[dict-item]
            )


class TestPlan:
    def test_round_trips_the_planner_payload(self) -> None:
        payload = {"clock": 5, "plan": {**ALL_OFF, "fan": True}, "reasons": ["x"]}

        plan = Plan.model_validate_json(json.dumps(payload))

        assert plan.plan.fan is True
        assert plan.model_dump() == payload


class TestCommands:
    def test_commands_are_the_strings_the_simulator_understands(self) -> None:
        assert ActuatorCommand.HEATER_ON == "HEATER_ON"
        assert ActuatorCommand.NUTRIENT_OFF == "NUTRIENT_OFF"

    @pytest.mark.parametrize(
        ("actuator", "on", "off"),
        [
            ("heater", "HEATER_ON", "HEATER_OFF"),
            ("fan", "FAN_ON", "FAN_OFF"),
            ("sprinklers", "SPRINKLERS_ON", "SPRINKLERS_OFF"),
            ("co2_injector", "CO2_ON", "CO2_OFF"),
            ("water_pump", "WATER_PUMP_ON", "WATER_PUMP_OFF"),
            ("acid_dosing", "ACID_DOSING_ON", "ACID_DOSING_OFF"),
            ("base_dosing", "BASE_DOSING_ON", "BASE_DOSING_OFF"),
            ("nutrient_dosing", "NUTRIENT_ON", "NUTRIENT_OFF"),
        ],
    )
    def test_command_for_each_actuator(self, actuator: str, on: str, off: str) -> None:
        assert command_for(actuator, True) == on
        assert command_for(actuator, False) == off

    def test_unknown_actuator_has_no_command(self) -> None:
        with pytest.raises(KeyError):
            command_for("blinds", True)

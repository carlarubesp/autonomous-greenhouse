import json
from typing import Any

import pytest
from pydantic import ValidationError

from greenhouse_common.messages import (
    ACTUATORS,
    ActuatorCommand,
    ActuatorReport,
    ActuatorState,
    Diagnosis,
    Plan,
    Reading,
    command_for,
)

TS = "2026-12-07T10:00:00Z"
STAMP: dict[str, Any] = {"run_id": "run-1", "seq": 42, "ts": TS}

READING: dict[str, Any] = {
    **STAMP,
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

        assert json.loads(reading.model_dump_json()) == READING

    def test_every_metric_is_required(self) -> None:
        incomplete = {k: v for k, v in READING.items() if k != "ph"}

        with pytest.raises(ValidationError):
            Reading.model_validate(incomplete)

    def test_rejects_a_non_numeric_metric(self) -> None:
        with pytest.raises(ValidationError):
            Reading.model_validate({**READING, "co2": "high"})


class TestStamp:
    """Every reading, diagnosis and plan says which run of the data source
    it comes from, its position in that run and when it was produced
    (ADR-0004)."""

    @pytest.mark.parametrize("field", ["run_id", "seq", "ts"])
    def test_is_required(self, field: str) -> None:
        with pytest.raises(ValidationError):
            Reading.model_validate({k: v for k, v in READING.items() if k != field})

    def test_seq_cannot_be_negative(self) -> None:
        with pytest.raises(ValidationError):
            Reading.model_validate({**READING, "seq": -1})

    def test_ts_must_have_a_time_zone(self) -> None:
        with pytest.raises(ValidationError):
            Reading.model_validate({**READING, "ts": "2026-12-07T10:00:00"})

    def test_ts_is_serialized_in_utc(self) -> None:
        reading = Reading.model_validate({**READING, "ts": "2026-12-07T11:00:00+01:00"})

        assert json.loads(reading.model_dump_json())["ts"] == TS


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


class TestActuatorReport:
    def test_carries_the_stamp_and_every_actuator(self) -> None:
        report = ActuatorReport.model_validate(
            {**STAMP, "actuators": {**ALL_OFF, "heater": True}}
        )

        assert (report.run_id, report.seq) == ("run-1", 42)
        assert report.actuators.heater is True

    @pytest.mark.parametrize("field", ["run_id", "seq", "ts", "actuators"])
    def test_every_field_is_required(self, field: str) -> None:
        data = {**STAMP, "actuators": ALL_OFF}
        del data[field]

        with pytest.raises(ValidationError):
            ActuatorReport.model_validate(data)


class TestDiagnosis:
    def test_bundles_reading_and_findings(self) -> None:
        diagnosis = Diagnosis.model_validate(
            {
                **STAMP,
                "clock": 12,
                "is_day": True,
                "reading": READING,
                "alarm": False,
                "symptoms": ["heating_risk"],
                "trends": {"co2": "going down"},
            }
        )

        assert json.loads(diagnosis.model_dump_json()) == {
            **STAMP,
            "clock": 12,
            "is_day": True,
            "reading": READING,
            "alarm": False,
            "symptoms": ["heating_risk"],
            "trends": {"co2": "going down"},
        }

    def test_rejects_an_unknown_trend(self) -> None:
        with pytest.raises(ValidationError):
            Diagnosis.model_validate(
                {
                    **STAMP,
                    "clock": 12,
                    "is_day": True,
                    "reading": READING,
                    "alarm": False,
                    "symptoms": [],
                    "trends": {"co2": "sideways"},
                }
            )


class TestPlan:
    def test_round_trips_the_planner_payload(self) -> None:
        payload = {
            **STAMP,
            "clock": 5,
            "plan": {**ALL_OFF, "fan": True},
            "reasons": ["x"],
        }

        plan = Plan.model_validate_json(json.dumps(payload))

        assert plan.plan.fan is True
        assert json.loads(plan.model_dump_json()) == payload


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


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity"])
def test_a_reading_that_is_not_a_finite_number_is_invalid(value: str) -> None:
    # A broken sensor must count as no reading, not as one that clears the
    # heater's overheat alarm (NaN > 32 is False).
    payload = (
        '{"run_id": "r", "seq": 0, "ts": "2026-12-18T10:00:00Z", "clock": 0,'
        ' "is_day": true, "temperature": ' + value + ', "relative_humidity": 70,'
        ' "soil_humidity": 40, "co2": 800, "ph": 6, "conductivity": 2}'
    )

    with pytest.raises(ValidationError):
        Reading.model_validate_json(payload)

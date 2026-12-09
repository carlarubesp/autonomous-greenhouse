"""Characterization tests: they pin down what the planner does today
(v0.1.0 behaviour), so later refactors can prove they change nothing."""

import json
from typing import Any

import pytest
from conftest import FakeMqttClient, actuator_report, diagnosis, load_service_module

planner_module = load_service_module("planner", "planner")

ALL_OFF = {
    "heater": False,
    "fan": False,
    "sprinklers": False,
    "co2_injector": False,
    "water_pump": False,
    "acid_dosing": False,
    "base_dosing": False,
    "nutrient_dosing": False,
}

# Day temperature: ideal 22, secure range 18-26.
DAY_TEMPERATURE = {"ideal": 22.0, "secure": [18.0, 26.0]}


@pytest.fixture
def planner() -> Any:
    instance = planner_module.Planner()
    instance.client = FakeMqttClient()
    instance.get_actuators = lambda: actuator_report()
    return instance


def plan_for(
    planner: Any, *, actuators: dict[str, bool] | None = None, **values: Any
) -> Any:
    """Build a plan for one reading and return the published payload."""
    if actuators is not None:
        planner.get_actuators = lambda: {**actuator_report(), "actuators": actuators}
    planner.build_plan(diagnosis(clock=5, **values))
    topic, payload = planner.client.published[-1]
    assert topic == "greenhouse/planner/plan"
    return json.loads(payload)


class TestApplyHysteresis:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [(17.9, True), (18.0, False), (21.9, False)],
    )
    def test_raising_actuator_turns_on_below_the_secure_range(
        self, planner: Any, value: float, expected: bool
    ) -> None:
        assert (
            planner.apply_hysteresis(False, value, DAY_TEMPERATURE, increases=True)
            is expected
        )

    @pytest.mark.parametrize(
        ("value", "expected"),
        [(19.0, True), (21.9, True), (22.0, False)],
    )
    def test_raising_actuator_stays_on_until_the_ideal(
        self, planner: Any, value: float, expected: bool
    ) -> None:
        assert (
            planner.apply_hysteresis(True, value, DAY_TEMPERATURE, increases=True)
            is expected
        )

    @pytest.mark.parametrize(
        ("value", "expected"),
        [(26.1, True), (26.0, False), (22.1, False)],
    )
    def test_lowering_actuator_turns_on_above_the_secure_range(
        self, planner: Any, value: float, expected: bool
    ) -> None:
        assert (
            planner.apply_hysteresis(False, value, DAY_TEMPERATURE, increases=False)
            is expected
        )

    @pytest.mark.parametrize(
        ("value", "expected"),
        [(25.0, True), (22.1, True), (22.0, False)],
    )
    def test_lowering_actuator_stays_on_until_the_ideal(
        self, planner: Any, value: float, expected: bool
    ) -> None:
        assert (
            planner.apply_hysteresis(True, value, DAY_TEMPERATURE, increases=False)
            is expected
        )


class TestBuildPlan:
    def test_ideal_reading_changes_nothing(self, planner: Any) -> None:
        payload = plan_for(planner)

        assert {k: payload[k] for k in ("clock", "plan", "reasons")} == {
            "clock": 5,
            "plan": ALL_OFF,
            "reasons": [],
        }

    def test_hot_day_turns_the_fan_on(self, planner: Any) -> None:
        payload = plan_for(planner, temperature=27.0)

        assert payload["plan"] == {**ALL_OFF, "fan": True}
        assert payload["reasons"] == ["temperature=27.00 -> fan ON"]

    def test_temperature_uses_the_night_profile_at_night(self, planner: Any) -> None:
        # 17 °C is below the day secure range (18-26): heater on by day.
        assert plan_for(planner, temperature=17.0)["plan"]["heater"] is True
        # 19 °C is fine by day but above the night secure range (14-18).
        assert plan_for(planner, temperature=19.0, is_day=False)["plan"]["fan"] is True

    def test_actuator_already_on_stays_on_until_the_ideal(self, planner: Any) -> None:
        payload = plan_for(
            planner, actuators={**ALL_OFF, "fan": True}, temperature=24.0
        )

        assert payload["plan"]["fan"] is True
        assert payload["reasons"] == []

    def test_actuator_turns_off_at_the_ideal(self, planner: Any) -> None:
        payload = plan_for(
            planner, actuators={**ALL_OFF, "fan": True}, temperature=21.0
        )

        assert payload["plan"]["fan"] is False
        assert payload["reasons"] == ["temperature=21.00 -> fan OFF"]

    @pytest.mark.parametrize(
        ("values", "actuator"),
        [
            ({"ph": 6.6}, "acid_dosing"),
            ({"ph": 5.4}, "base_dosing"),
            ({"soil_humidity": 29.0}, "water_pump"),
            ({"co2": 399.0}, "co2_injector"),
            ({"conductivity": 1.4}, "nutrient_dosing"),
        ],
    )
    def test_each_metric_drives_its_actuator(
        self, planner: Any, values: dict[str, Any], actuator: str
    ) -> None:
        assert plan_for(planner, **values)["plan"][actuator] is True

    def test_dry_soil_turns_on_pump_and_sprinklers(self, planner: Any) -> None:
        payload = plan_for(planner, soil_humidity=29.0)

        assert payload["reasons"] == [
            "soil_humidity=29.00 -> water_pump ON",
            "soil_humidity=29.00 -> sprinklers ON",
        ]

    def test_soil_humidity_claims_the_sprinklers_before_air_humidity(
        self, planner: Any
    ) -> None:
        # Known limitation: low relative humidity cannot turn the sprinklers on,
        # because soil humidity decides them first.
        payload = plan_for(planner, relative_humidity=55.0)

        assert payload["plan"]["sprinklers"] is False

    def test_no_actuator_lowers_co2_or_conductivity(self, planner: Any) -> None:
        # Known limitation: high CO2 or conductivity changes nothing.
        payload = plan_for(planner, co2=1200.0, conductivity=3.0)

        assert payload["plan"] == ALL_OFF

    def test_unreadable_actuator_state_publishes_nothing(self, planner: Any) -> None:
        planner.get_actuators = lambda: None

        planner.build_plan(diagnosis(clock=5))

        assert planner.client.published == []

    def test_the_plan_carries_the_run_and_seq_of_its_reading(
        self, planner: Any
    ) -> None:
        planner.get_actuators = lambda: actuator_report(run_id="run-7", seq=41)
        planner.build_plan(diagnosis(run_id="run-7", seq=41))

        _, payload = planner.client.published[-1]
        plan = json.loads(payload)
        assert (plan["run_id"], plan["seq"]) == ("run-7", 41)
        assert plan["ts"].endswith("Z")


class TestActuatorStateOfTheTick:
    """The planner decides only on the actuator state of the diagnosis's tick
    or a later one (ADR-0009); otherwise it skips the tick."""

    @pytest.mark.parametrize(
        "state",
        [
            actuator_report(run_id="run-1", seq=0),
            actuator_report(run_id="run-0", seq=99),
        ],
        ids=["older tick", "another run"],
    )
    def test_a_stale_state_skips_the_plan(
        self, planner: Any, state: dict[str, Any], caplog: pytest.LogCaptureFixture
    ) -> None:
        planner.get_actuators = lambda: state

        planner.build_plan(diagnosis(run_id="run-1", seq=1))

        assert planner.client.published == []
        assert "Skipped plan" in caplog.text

    def test_a_later_state_is_used(self, planner: Any) -> None:
        planner.get_actuators = lambda: actuator_report(seq=2, fan=True)

        payload = plan_for(planner, temperature=24.0)

        assert payload["plan"]["fan"] is True

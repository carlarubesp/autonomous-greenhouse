"""Characterization tests for the simulator (managed-resources).

They pin down what the simulator does today, so the physics can be
rebalanced later (phase 2) knowing exactly what changes.
"""

from typing import Any

import pytest
from conftest import load_service_module

from greenhouse_common.messages import ActuatorCommand, Reading

greenhouse_module = load_service_module("managed-resources", "greenhouse")
metrics = load_service_module("managed-resources", "calculate_metrics")
CalculateMetrics = metrics.CalculateMetrics


@pytest.fixture
def greenhouse() -> Any:
    return greenhouse_module.Greenhouse()


@pytest.fixture
def no_noise(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(metrics.random, "uniform", lambda a, b: 0.0)


def run_day(greenhouse: Any, ticks: int) -> list[dict[str, Any]]:
    readings = []
    for _ in range(ticks):
        greenhouse.next()
        readings.append(greenhouse.read_sensors())
    return readings


class TestClock:
    def test_the_first_reading_is_minute_one(self, greenhouse: Any) -> None:
        greenhouse.next()

        assert greenhouse.read_sensors()["clock"] == 1

    def test_the_clock_advances_one_minute_per_tick(self, greenhouse: Any) -> None:
        clocks = [r["clock"] for r in run_day(greenhouse, 5)]

        assert clocks == [1, 2, 3, 4, 5]


class TestReading:
    def test_is_a_valid_reading_message(self, greenhouse: Any) -> None:
        greenhouse.next()

        Reading.model_validate(greenhouse.read_sensors())

    def test_metrics_are_rounded_to_two_decimals(self, greenhouse: Any) -> None:
        greenhouse.next()
        reading = greenhouse.read_sensors()

        for name in ("temperature", "relative_humidity", "co2", "ph"):
            assert reading[name] == round(reading[name], 2)


ACTUATOR_OF = {
    "HEATER": "heater",
    "FAN": "fan",
    "SPRINKLERS": "sprinklers",
    "WATER_PUMP": "water_pump",
    "CO2": "co2_injector",
    "ACID_DOSING": "acid_dosing",
    "BASE_DOSING": "base_dosing",
    "NUTRIENT": "nutrient_dosing",
}


class TestCommands:
    @pytest.mark.parametrize("command", list(ActuatorCommand))
    def test_each_command_switches_its_actuator(
        self, greenhouse: Any, command: ActuatorCommand
    ) -> None:
        prefix, _, state = command.value.rpartition("_")
        actuator = ACTUATOR_OF[prefix]
        setattr(greenhouse, actuator, state == "OFF")

        greenhouse.apply_action(command.value)

        assert getattr(greenhouse, actuator) is (state == "ON")


@pytest.mark.usefixtures("no_noise")
class TestPhysics:
    """Each metric moves a fixed fraction towards its outside value, plus
    the effect of the actuators that are on (noise removed)."""

    def test_temperature_follows_the_outside_by_day_and_night(self) -> None:
        assert CalculateMetrics.change_temperature(20, True, False, False) == (
            pytest.approx(20 + (35 - 20) * 0.07)
        )
        assert CalculateMetrics.change_temperature(20, False, False, False) == (
            pytest.approx(20 + (8 - 20) * 0.07)
        )

    def test_heater_and_fan(self) -> None:
        base = CalculateMetrics.change_temperature(20, True, False, False)

        assert CalculateMetrics.change_temperature(
            20, True, True, False
        ) == pytest.approx(base + 0.5)
        assert CalculateMetrics.change_temperature(
            20, True, False, True
        ) == pytest.approx(base - 0.3)

    def test_relative_humidity(self) -> None:
        assert CalculateMetrics.change_rel_humidity(
            70, True, True, True
        ) == pytest.approx(70 + (55 - 70) * 0.07 - 0.12 + 0.16)

    def test_soil_humidity(self) -> None:
        assert CalculateMetrics.change_soil_humidity(
            40, True, True, True
        ) == pytest.approx(40 + (25 - 40) * 0.08 - 0.3 + 0.37 + 0.4)

    def test_co2(self) -> None:
        assert CalculateMetrics.change_co2(800, False, True, True) == (
            pytest.approx(800 + (550 - 800) * 0.05 - 25 + 40)
        )

    def test_ph(self) -> None:
        assert CalculateMetrics.change_ph(6.0, True, True) == pytest.approx(
            6.0 + (6.5 - 6.0) * 0.03 - 0.04 + 0.027
        )

    def test_conductivity(self) -> None:
        assert CalculateMetrics.change_conductivity(2.0, True, True) == (
            pytest.approx(2.0 + (0.5 - 2.0) * 0.08 + 0.15 - 0.1)
        )

    @pytest.mark.parametrize(
        ("call", "limit"),
        [
            (lambda: CalculateMetrics.change_temperature(45, True, True, False), 40),
            (
                lambda: CalculateMetrics.change_rel_humidity(150, False, False, True),
                100,
            ),
            (lambda: CalculateMetrics.change_ph(9.0, False, True), 8.0),
            (lambda: CalculateMetrics.change_conductivity(7.0, True, False), 6.0),
            (lambda: CalculateMetrics.change_co2(2500, False, False, True), 2000),
        ],
    )
    def test_values_are_clamped(self, call: Any, limit: float) -> None:
        assert call() == limit

    def test_known_limitation_day_equilibrium_is_too_hot(self) -> None:
        # Phase 2 rebalances this: with the heater off and the fan on all
        # day, the temperature settles near 30.7 °C, above the ideal 22 °C
        # and close to the 32 °C alarm.
        temperature = 22.0
        for _ in range(500):
            temperature = CalculateMetrics.change_temperature(
                temperature, True, False, True
            )

        assert temperature == pytest.approx(35 - 0.3 / 0.07, abs=0.01)

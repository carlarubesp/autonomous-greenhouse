"""Characterization tests for the simulator (managed-resources).

They pin down what the simulator does today, so the physics can be
rebalanced later (phase 2) knowing exactly what changes.
"""

from datetime import UTC, datetime
from typing import Any

import pytest
from conftest import FakeMqttClient, load_service_module

from greenhouse_common.messages import ActuatorCommand, ActuatorReport, Reading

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


class TestDayAndNight:
    """The documented contract (docs/design.typ, ADR-0004): the clock runs
    from 0 to 1439; minutes 0-719 are day and 720-1439 are night."""

    def test_the_clock_runs_from_0_to_1439(self, greenhouse: Any) -> None:
        clocks = [r["clock"] for r in run_day(greenhouse, 2 * 1440)]

        assert min(clocks) == 0
        assert max(clocks) == 1439
        assert clocks[1438:1441] == [1439, 0, 1]

    def test_is_day_exactly_before_minute_720(self, greenhouse: Any) -> None:
        for r in run_day(greenhouse, 2 * 1440):
            assert r["is_day"] is (r["clock"] < 720), r["clock"]

    @pytest.mark.usefixtures("no_noise")
    @pytest.mark.parametrize(("before", "night"), [(718, False), (719, True)])
    def test_each_minute_is_simulated_with_its_own_profile(
        self, greenhouse: Any, before: int, night: bool
    ) -> None:
        greenhouse.clock = before
        greenhouse.temperature = 20.0

        greenhouse.next()

        expected = CalculateMetrics.change_temperature(20.0, not night, False, False)
        assert greenhouse.read_sensors()["temperature"] == round(expected, 2)


class TestStamp:
    def test_seq_starts_at_0_and_never_wraps(self, greenhouse: Any) -> None:
        seqs = [r["seq"] for r in run_day(greenhouse, 1441)]

        assert seqs == list(range(1441))

    def test_run_id_is_fixed_for_a_run_and_new_for_each_run(self) -> None:
        first = greenhouse_module.Greenhouse()
        second = greenhouse_module.Greenhouse()

        ids = {r["run_id"] for r in run_day(first, 3)}

        assert len(ids) == 1
        assert ids != {r["run_id"] for r in run_day(second, 1)}

    def test_ts_is_the_current_utc_time(self, greenhouse: Any) -> None:
        before = datetime.now(UTC)
        greenhouse.next()
        ts = Reading.model_validate(greenhouse.read_sensors()).ts

        assert before <= ts <= datetime.now(UTC)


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


class TestActuatorReport:
    """Every tick the simulator reports the real state of its actuators,
    stamped like the reading of that tick (ADR-0009)."""

    def test_the_report_has_the_stamp_of_the_reading(self, greenhouse: Any) -> None:
        greenhouse.next()

        report = greenhouse.report_actuators()
        reading = greenhouse.read_sensors()

        assert (report["run_id"], report["seq"]) == (reading["run_id"], reading["seq"])

    def test_the_report_shows_the_actuators_as_they_are(self, greenhouse: Any) -> None:
        greenhouse.apply_action(ActuatorCommand.HEATER_ON)
        greenhouse.next()

        actuators = greenhouse.report_actuators()["actuators"]

        assert actuators["heater"] is True
        assert actuators["fan"] is False

    def test_each_tick_publishes_the_state_retained_and_then_the_reading(
        self, greenhouse: Any
    ) -> None:
        client = FakeMqttClient()

        greenhouse.tick(client)

        topics = [topic for topic, _ in client.published]
        assert topics == ["greenhouse/actuators/state", "greenhouse/sensors/status"]
        assert client.retained == ["greenhouse/actuators/state"]
        report = ActuatorReport.model_validate_json(client.published[0][1])
        reading = Reading.model_validate_json(client.published[1][1])
        assert report.seq == reading.seq == 0

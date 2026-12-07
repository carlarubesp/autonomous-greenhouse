"""Characterization tests: they pin down what the analyzer does today
(v0.1.0 behaviour), so later refactors can prove they change nothing."""

import json
from typing import Any

import pytest
from conftest import FakeMqttClient, load_service_module, reading

analyzer_module = load_service_module("analyzer", "analyzer")


@pytest.fixture
def analyzer() -> Any:
    instance = analyzer_module.Analyzer()
    instance.client = FakeMqttClient()
    return instance


def window(last_clock: int, **values: float) -> list[dict[str, Any]]:
    """Twenty readings ending at ``last_clock`` with the given metric values."""
    return [
        reading(clock=clock, **values)
        for clock in range(last_clock - 19, last_clock + 1)
    ]


class TestCheckSensors:
    def test_no_readings_is_not_an_alarm(self, analyzer: Any) -> None:
        assert analyzer.check_sensors([]) is False

    def test_ideal_values_are_not_an_alarm(self, analyzer: Any) -> None:
        assert analyzer.check_sensors([reading()]) is False

    def test_only_the_last_reading_counts(self, analyzer: Any) -> None:
        readings = [reading(temperature=40.0), reading()]

        assert analyzer.check_sensors(readings) is False

    @pytest.mark.parametrize(
        ("metric", "value"),
        [
            ("temperature", 32.1),
            ("temperature", 11.9),
            ("relative_humidity", 85.1),
            ("relative_humidity", 49.9),
            ("soil_humidity", 80.1),
            ("soil_humidity", 19.9),
            ("co2", 1500.1),
            ("co2", 349.9),
            ("ph", 7.1),
            ("ph", 4.9),
            ("conductivity", 3.6),
            ("conductivity", 0.9),
        ],
    )
    def test_value_outside_alarm_range_is_an_alarm(
        self, analyzer: Any, metric: str, value: float
    ) -> None:
        assert analyzer.check_sensors([reading(**{metric: value})]) is True

    def test_alarm_limits_are_exclusive(self, analyzer: Any) -> None:
        assert analyzer.check_sensors([reading(temperature=32.0)]) is False
        assert analyzer.check_sensors([reading(ph=5.0)]) is False

    def test_temperature_uses_the_night_profile_at_night(self, analyzer: Any) -> None:
        # 25 °C is fine by day (alarm above 32) but an alarm at night (above 22).
        assert analyzer.check_sensors([reading(temperature=25.0)]) is False
        assert analyzer.check_sensors([reading(temperature=25.0, is_day=False)]) is True

    def test_missing_metric_is_skipped(self, analyzer: Any) -> None:
        partial = reading()
        del partial["co2"]

        assert analyzer.check_sensors([partial]) is False


class TestCheckSymptoms:
    def test_no_readings_has_no_symptoms(self, analyzer: Any) -> None:
        assert analyzer.check_symptoms([]) == []

    def test_ideal_values_have_no_symptoms(self, analyzer: Any) -> None:
        assert analyzer.check_symptoms([reading()]) == []

    def test_freezing_risk_uses_the_night_limit_even_by_day(
        self, analyzer: Any
    ) -> None:
        # Below 10 °C (night alarm minimum), whatever the profile.
        assert analyzer.check_symptoms([reading(temperature=9.9)]) == ["freezing_risk"]
        assert analyzer.check_symptoms([reading(temperature=11.0)]) == []

    def test_heating_risk_is_heat_with_dry_soil(self, analyzer: Any) -> None:
        hot_dry = reading(temperature=33.0, soil_humidity=19.0)

        assert analyzer.check_symptoms([hot_dry]) == ["heating_risk"]

    def test_mold_risk_is_heat_with_wet_soil(self, analyzer: Any) -> None:
        hot_wet = reading(temperature=33.0, soil_humidity=81.0)

        assert analyzer.check_symptoms([hot_wet]) == ["mold_risk"]

    def test_heat_alone_is_not_a_symptom(self, analyzer: Any) -> None:
        assert analyzer.check_symptoms([reading(temperature=33.0)]) == []

    def test_heat_limit_follows_the_profile(self, analyzer: Any) -> None:
        # 25 °C is above the night alarm maximum (22) but not the day one (32).
        night = reading(temperature=25.0, soil_humidity=19.0, is_day=False)
        day = reading(temperature=25.0, soil_humidity=19.0)

        assert analyzer.check_symptoms([night]) == ["heating_risk"]
        assert analyzer.check_symptoms([day]) == []


class TestTwentyMinuteAverage:
    def test_no_readings(self, analyzer: Any) -> None:
        assert analyzer.twenty_min_average([]) is None

    @pytest.mark.parametrize("clock", [1, 19, 21, 39])
    def test_only_at_multiples_of_twenty(self, analyzer: Any, clock: int) -> None:
        assert analyzer.twenty_min_average([reading(clock=clock)]) is None

    def test_also_at_midnight(self, analyzer: Any) -> None:
        # The simulator clock wraps from 1439 to 0, so minute 0 closes the
        # last twenty-minute window of the day.
        assert analyzer.twenty_min_average([reading(clock=0)]) is not None

    def test_averages_every_metric_over_the_window(self, analyzer: Any) -> None:
        readings = [reading(clock=19, temperature=20.0), reading(clock=20, ph=7.0)]

        avg = analyzer.twenty_min_average(readings)

        assert avg == {
            "temperature": 21.0,
            "relative_humidity": 70.0,
            "soil_humidity": 40.0,
            "co2": 800.0,
            "ph": 6.5,
            "conductivity": 2.0,
        }


class TestCheckTendency:
    def test_first_window_sets_the_baseline(self, analyzer: Any) -> None:
        assert analyzer.check_tendency(window(20)) == {}
        assert analyzer.last_avg is not None

    def test_change_above_ten_percent_is_a_trend(self, analyzer: Any) -> None:
        analyzer.check_tendency(window(20, temperature=20.0, co2=800.0))

        trends = analyzer.check_tendency(window(40, temperature=22.1, co2=700.0))

        assert trends == {"temperature": "going up", "co2": "going down"}

    def test_change_of_ten_percent_or_less_is_not_a_trend(self, analyzer: Any) -> None:
        analyzer.check_tendency(window(20, temperature=20.0))

        assert analyzer.check_tendency(window(40, temperature=22.0)) == {}

    def test_baseline_moves_to_the_latest_window(self, analyzer: Any) -> None:
        analyzer.check_tendency(window(20, temperature=20.0))
        analyzer.check_tendency(window(40, temperature=30.0))

        assert analyzer.check_tendency(window(60, temperature=30.0)) == {}

    def test_between_windows_nothing_changes(self, analyzer: Any) -> None:
        analyzer.check_tendency(window(20, temperature=20.0))

        assert analyzer.check_tendency(window(39, temperature=30.0)) == {}
        assert analyzer.last_avg["temperature"] == 20.0

    def test_zero_baseline_is_ignored(self, analyzer: Any) -> None:
        analyzer.check_tendency(window(20, co2=0.0))

        assert "co2" not in analyzer.check_tendency(window(40, co2=500.0))


class TestAnalyze:
    def test_no_readings_gives_no_diagnosis(self, analyzer: Any) -> None:
        analyzer.get_sensors_info = lambda: []

        assert analyzer.analyze() is None

    def test_diagnosis_bundles_the_last_reading_and_findings(
        self, analyzer: Any
    ) -> None:
        last = reading(clock=7, temperature=33.0, soil_humidity=19.0)
        analyzer.get_sensors_info = lambda: [reading(), last]

        diagnosis = analyzer.analyze()

        ts = diagnosis.pop("ts")
        assert diagnosis == {
            "run_id": "run-1",
            "seq": 1,
            "clock": 7,
            "is_day": True,
            "reading": last,
            "alarm": True,
            "symptoms": ["heating_risk"],
            "trends": {},
        }
        assert ts.endswith("Z")

    def test_the_diagnosis_can_be_published(self, analyzer: Any) -> None:
        analyzer.get_sensors_info = lambda: [reading()]

        analyzer.command_planner(analyzer.analyze())

        _, payload = analyzer.client.published[-1]
        assert json.loads(payload)["seq"] == 1

    def test_command_planner_publishes_the_diagnosis(self, analyzer: Any) -> None:
        analyzer.command_planner({"clock": 7})

        assert analyzer.client.published == [
            ("greenhouse/analyzer/command", '{"clock": 7}')
        ]

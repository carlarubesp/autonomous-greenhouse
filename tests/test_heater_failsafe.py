"""The heater cannot stay on without control (ADR-0011).

With readings, it is switched off above the alarm maximum whatever the plan
says. Without readings, it goes through cycles of 10 min on and 20 min off.
"""

import logging

import pytest
from conftest import actuator_report
from executor_bench import ALL_OFF_COMMANDS, Bench, executor_module

HOT_DAY = 32.5  # alarm maximum by day: 32.0
HOT_NIGHT = 22.5  # alarm maximum at night: 22.0


@pytest.fixture
def bench() -> Bench:
    return Bench()


def errors(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.levelname == "ERROR"]


# --- With readings: the alarm maximum -------------------------------------


@pytest.mark.parametrize(
    ("is_day", "temperature"), [(True, HOT_DAY), (False, HOT_NIGHT)]
)
def test_above_the_alarm_maximum_the_heater_is_switched_off(
    bench: Bench, caplog: pytest.LogCaptureFixture, is_day: bool, temperature: float
) -> None:
    bench.reading(is_day=is_day, temperature=temperature)

    assert bench.commands() == ["HEATER_OFF"]
    limit = 32.0 if is_day else 22.0
    assert errors(caplog) == [
        f"Temperature {temperature} above the alarm maximum {limit}: heater forced OFF"
    ]


@pytest.mark.parametrize(
    ("is_day", "temperature"), [(True, 32.0), (True, 25.0), (False, 22.0)]
)
def test_at_or_below_the_maximum_nothing_happens(
    bench: Bench, is_day: bool, temperature: float
) -> None:
    bench.reading(is_day=is_day, temperature=temperature)

    assert bench.commands() == []


def test_the_alert_is_given_once_while_it_stays_hot(
    bench: Bench, caplog: pytest.LogCaptureFixture
) -> None:
    for seq in range(1, 6):
        bench.reading(seq=seq, temperature=HOT_DAY)

    assert bench.commands() == ["HEATER_OFF"]
    assert len(errors(caplog)) == 1


def test_while_hot_a_plan_cannot_switch_the_heater_on(
    bench: Bench, caplog: pytest.LogCaptureFixture
) -> None:
    bench.reading(seq=1, temperature=HOT_DAY)
    bench.commands()

    bench.plan(1, actuator_report(), heater=True, fan=True)

    assert bench.commands() == ["FAN_ON"]
    assert "Plan wanted the heater ON above the alarm maximum" in caplog.text


def test_while_hot_a_plan_that_keeps_it_on_switches_it_off(bench: Bench) -> None:
    # The OFF of the alarm was lost and the heater still shows as on.
    bench.reading(seq=1, temperature=HOT_DAY)
    bench.commands()

    bench.plan(1, actuator_report(heater=True), heater=True)

    assert bench.commands() == ["HEATER_OFF"]


def test_while_hot_a_heater_that_shows_on_is_switched_off_again(
    bench: Bench,
) -> None:
    bench.reading(seq=1, temperature=HOT_DAY)
    bench.commands()

    bench.state(seq=2, heater=True)

    assert bench.commands() == ["HEATER_OFF"]


def test_back_below_the_maximum_plans_rule_again(
    bench: Bench, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="executor")
    bench.reading(seq=1, temperature=HOT_DAY)
    bench.reading(seq=2, temperature=31.0)
    bench.commands()

    bench.plan(2, actuator_report(seq=2), heater=True)

    assert bench.commands() == ["HEATER_ON"]
    assert "Temperature 31.0 back at or below the alarm maximum" in caplog.text


def test_a_heater_that_shows_on_is_left_to_the_plan_when_not_hot(
    bench: Bench,
) -> None:
    bench.reading(seq=1, temperature=20.0)
    bench.state(seq=2, heater=True)

    assert bench.commands() == []


# --- Without readings: cycles of 10 min on and 20 min off ------------------

ON = 600  # seconds: 10 min on
REST = 1200  # seconds: 20 min off


def test_the_cycle_lasts_10_and_20_minutes_by_default() -> None:
    durations = executor_module.heater_durations({})

    assert (durations.max_on, durations.rest) == (ON, REST)


def silent_night(bench: Bench, heater: bool | None) -> None:
    """A night reading, the state of the heater, then 30 s of silence."""
    bench.reading(seq=1, is_day=False, temperature=15.0)
    if heater is not None:
        bench.state(seq=1, heater=heater)
    bench.after(30)
    assert "HEATER_OFF" not in bench.commands()


def test_a_heater_that_was_on_goes_through_on_off_cycles(
    bench: Bench, caplog: pytest.LogCaptureFixture
) -> None:
    silent_night(bench, heater=True)

    bench.after(ON - 1)
    assert bench.commands() == []
    bench.after(1)
    assert bench.commands() == ["HEATER_OFF"]

    bench.after(REST - 1)
    assert bench.commands() == []
    bench.after(1)
    assert bench.commands() == ["HEATER_ON"]

    bench.after(ON)
    assert bench.commands() == ["HEATER_OFF"]
    assert (
        f"Heater on for {ON} s without readings: switching it OFF for {REST} s"
        in caplog.text
    )
    assert (
        f"Heater rest over, still no readings: switching it ON for {ON} s"
        in caplog.text
    )


def test_a_heater_that_was_off_is_never_switched_on(bench: Bench) -> None:
    silent_night(bench, heater=False)

    for _ in range(4):
        bench.after(ON + REST)

    assert bench.commands() == []


def test_a_heater_of_unknown_state_is_switched_off_and_left_off(
    bench: Bench,
) -> None:
    silent_night(bench, heater=None)

    bench.after(ON)
    assert bench.commands() == ["HEATER_OFF"]
    for _ in range(4):
        bench.after(ON + REST)
    assert bench.commands() == []


def test_during_the_rest_a_heater_that_shows_on_is_chased(bench: Bench) -> None:
    # Retries every two ticks, and after the error of the second retry it
    # starts again: a heater left on without readings is never given up on.
    silent_night(bench, heater=True)
    bench.after(ON)
    bench.commands()

    for seq in range(2, 10):
        bench.state(seq=seq, heater=True)

    assert bench.commands() == ["HEATER_OFF"] * 4


def test_while_it_heats_a_heater_that_shows_on_is_left_on(bench: Bench) -> None:
    silent_night(bench, heater=True)

    bench.state(seq=2, heater=True)

    assert bench.commands() == []


def test_by_day_there_is_no_cycle(bench: Bench) -> None:
    bench.reading(seq=1, is_day=True)
    bench.state(seq=1, heater=True)
    bench.after(30)
    assert set(bench.commands()) == ALL_OFF_COMMANDS

    for _ in range(4):
        bench.after(ON + REST)

    assert bench.commands() == []


def test_readings_back_end_the_cycle(bench: Bench) -> None:
    silent_night(bench, heater=True)
    bench.after(ON)
    bench.commands()

    # Readings keep arriving for longer than the rest would last.
    for seq in range(2, 50):
        bench.reading(seq=seq, is_day=False, temperature=12.0)
        bench.after(29)

    assert bench.commands() == []


def test_a_new_silence_starts_a_new_cycle(bench: Bench) -> None:
    silent_night(bench, heater=True)
    bench.after(ON)
    bench.reading(seq=2, is_day=False, temperature=12.0)
    bench.state(seq=2, heater=True)  # the planner switched it on again
    bench.commands()

    bench.after(30)
    assert "HEATER_OFF" not in bench.commands()
    bench.after(ON - 1)
    assert bench.commands() == []
    bench.after(1)
    assert bench.commands() == ["HEATER_OFF"]


@pytest.mark.parametrize(
    ("variable", "name"),
    [("HEATER_MAX_ON_SECONDS", "max_on"), ("HEATER_REST_SECONDS", "rest")],
)
def test_the_durations_come_from_the_environment(variable: str, name: str) -> None:
    durations = executor_module.heater_durations({variable: "45"})

    assert getattr(durations, name) == 45


# --- From the review --------------------------------------------------------


@pytest.mark.parametrize(
    ("is_day", "temperature"), [(True, HOT_DAY), (False, HOT_NIGHT)]
)
def test_after_a_hot_reading_the_cycle_never_switches_it_on(
    bench: Bench, is_day: bool, temperature: float
) -> None:
    bench.reading(seq=1, is_day=is_day, temperature=temperature)
    bench.state(seq=1, heater=True)  # the OFF has not taken effect yet
    bench.after(30)
    bench.commands()

    for _ in range(4):
        bench.after(ON + REST)

    assert "HEATER_ON" not in bench.commands()


def test_a_heater_on_command_not_yet_seen_counts_as_unknown(bench: Bench) -> None:
    # The plan switched it on, the sensors went down before the report showed
    # it: the last report says off, but it may well be on.
    bench.reading(seq=1, is_day=False, temperature=12.0)
    bench.state(seq=1)
    bench.plan(1, actuator_report(), heater=True)
    assert bench.commands() == ["HEATER_ON"]
    bench.after(30)
    bench.commands()

    bench.after(ON)
    assert bench.commands() == ["HEATER_OFF"]
    for _ in range(4):
        bench.after(ON + REST)
    assert bench.commands() == []


@pytest.mark.parametrize("phase_after", [ON, 0], ids=["resting", "heating"])
def test_readings_back_hand_the_heater_to_the_plans(
    bench: Bench, phase_after: float
) -> None:
    silent_night(bench, heater=True)
    bench.after(phase_after)
    bench.commands()

    bench.reading(seq=2, is_day=False, temperature=12.0)
    bench.state(seq=2, heater=True)
    assert bench.commands() == []

    bench.plan(2, actuator_report(seq=2, heater=True), heater=True)
    assert bench.commands() == []


def test_a_repeated_hot_reading_does_not_trip_the_alarm(bench: Bench) -> None:
    bench.reading(seq=2, temperature=20.0)

    bench.reading(seq=1, temperature=HOT_DAY)

    assert bench.commands() == []


def test_the_executor_takes_the_durations_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HEATER_MAX_ON_SECONDS", "45")
    monkeypatch.setenv("HEATER_REST_SECONDS", "90")
    bench = Bench()
    silent_night(bench, heater=True)

    bench.after(44)
    assert bench.commands() == []
    bench.after(1)
    assert bench.commands() == ["HEATER_OFF"]
    bench.after(90)
    assert bench.commands() == ["HEATER_ON"]


@pytest.mark.parametrize("value", ["0", "-5", "inf", "nan", "ten"])
def test_a_duration_that_is_not_a_positive_number_is_refused(value: str) -> None:
    with pytest.raises(ValueError, match="HEATER_MAX_ON_SECONDS"):
        executor_module.heater_durations({"HEATER_MAX_ON_SECONDS": value})

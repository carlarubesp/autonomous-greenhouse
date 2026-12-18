"""When readings stop, the executor switches the actuators to a safe state."""

import json
import logging
import threading
from types import SimpleNamespace
from typing import Any

import pytest
from conftest import (
    ALL_OFF,
    FakeMessage,
    FakeMqttClient,
    actuator_report,
    load_service_module,
    reading,
)

executor_module = load_service_module("executor", "executor")

ALL_OFF_COMMANDS = {
    "HEATER_OFF",
    "FAN_OFF",
    "SPRINKLERS_OFF",
    "CO2_OFF",
    "WATER_PUMP_OFF",
    "ACID_DOSING_OFF",
    "BASE_DOSING_OFF",
    "NUTRIENT_OFF",
}


class Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


class DeadKnowledge:
    """The safe state must not need Knowledge."""

    def get_actuators(self) -> dict[str, Any]:
        raise ConnectionError("Knowledge is down")


class Bench:
    """An executor with a fake clock, broker and Knowledge."""

    def __init__(self) -> None:
        self.clock = Clock()
        self.executor: Any = executor_module.Executor(clock=self.clock)
        self.executor.client = self.client = FakeMqttClient()
        self.executor.knowledge = DeadKnowledge()

    def send(self, topic: str, payload: dict[str, Any]) -> None:
        self.executor.on_message(
            None, None, FakeMessage(topic, json.dumps(payload).encode())
        )

    def reading(self, **overrides: Any) -> None:
        self.send("greenhouse/sensors/status", reading(**overrides))

    def state(self, seq: int = 1, run_id: str = "run-1", **actuators: bool) -> None:
        self.send(
            "greenhouse/actuators/state",
            actuator_report(run_id=run_id, seq=seq, **actuators),
        )

    def plan(self, seq: int, knowledge: Any, **plan: bool) -> None:
        """Send a plan. ``knowledge`` is a fake, or the report it returns."""
        if isinstance(knowledge, dict):
            knowledge = SimpleNamespace(get_actuators=lambda report=knowledge: report)
        self.executor.knowledge = knowledge
        self.send(
            "greenhouse/planner/plan",
            {
                "run_id": "run-1",
                "seq": seq,
                "ts": "2026-12-13T10:00:02Z",
                "clock": seq,
                "plan": {**ALL_OFF, **plan},
                "reasons": [],
            },
        )

    def after(self, seconds: float) -> None:
        self.clock.now += seconds
        self.executor.check_readings()

    def commands(self) -> list[str]:
        """The commands sent since the last call."""
        sent = [str(payload) for _, payload in self.client.published]
        self.client.published.clear()
        return sent


@pytest.fixture
def bench() -> Bench:
    return Bench()


def errors(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.levelname == "ERROR"]


def test_the_executor_listens_to_the_readings(bench: Bench) -> None:
    assert ("greenhouse/sensors/status", 0) in executor_module.MQTT_TOPICS


def test_nothing_happens_while_readings_arrive(bench: Bench) -> None:
    for seq in range(1, 10):
        bench.reading(seq=seq)
        bench.after(29)

    assert bench.commands() == []


def test_by_day_everything_is_switched_off(
    bench: Bench, caplog: pytest.LogCaptureFixture
) -> None:
    bench.reading(is_day=True)
    bench.after(29.5)
    assert bench.commands() == []

    bench.after(0.5)

    # Every OFF is sent, whatever the last known state: it may be old.
    commands = bench.commands()
    assert set(commands) == ALL_OFF_COMMANDS
    assert len(commands) == len(ALL_OFF_COMMANDS)
    assert set(bench.client.qos) == {1}
    assert errors(caplog) == [
        "Sensors down: no new reading for 30 s. Switching to the safe state"
    ]


def test_by_night_the_heater_keeps_its_state(bench: Bench) -> None:
    bench.reading(is_day=False)
    bench.after(30)

    assert set(bench.commands()) == ALL_OFF_COMMANDS - {"HEATER_OFF"}


def test_without_any_reading_the_heater_keeps_its_state(bench: Bench) -> None:
    # An executor that starts with the sensors already down does not know
    # whether it is night. The count starts when it starts.
    bench.after(29.5)
    assert bench.commands() == []

    bench.after(0.5)

    assert set(bench.commands()) == ALL_OFF_COMMANDS - {"HEATER_OFF"}


def test_the_alert_and_the_commands_are_not_repeated(
    bench: Bench, caplog: pytest.LogCaptureFixture
) -> None:
    bench.after(30)
    bench.commands()
    for _ in range(100):
        bench.after(1)

    assert bench.commands() == []
    assert len(errors(caplog)) == 1


@pytest.mark.parametrize(
    "payload",
    [b"{", json.dumps(reading(seq=1)).encode(), json.dumps({"seq": 2}).encode()],
    ids=["broken", "repeated", "incomplete"],
)
def test_only_new_valid_readings_count(bench: Bench, payload: bytes) -> None:
    # A gateway stuck on its last reading is as blind as a silent one.
    bench.reading(seq=1)
    bench.after(20)
    bench.executor.on_message(
        None, None, FakeMessage("greenhouse/sensors/status", payload)
    )
    bench.after(10)

    assert set(bench.commands()) == ALL_OFF_COMMANDS


def test_the_actuator_state_does_not_count_as_a_reading(bench: Bench) -> None:
    bench.reading()
    bench.after(20)
    bench.state(seq=2)
    bench.after(10)

    assert set(bench.commands()) == ALL_OFF_COMMANDS


def test_an_actuator_that_shows_on_is_switched_off_again(bench: Bench) -> None:
    bench.reading()
    bench.after(30)
    bench.commands()

    bench.state(seq=2, acid_dosing=True)

    assert bench.commands() == ["ACID_DOSING_OFF"]


def test_an_actuator_that_stays_on_is_chased_and_reported(
    bench: Bench, caplog: pytest.LogCaptureFixture
) -> None:
    # One command and two retries, an error, and then again: an acid pump
    # that is on with the sensors down is never given up on.
    bench.reading()
    bench.after(30)
    bench.commands()
    for seq in range(2, 9):
        bench.state(seq=seq, acid_dosing=True)

    assert bench.commands() == ["ACID_DOSING_OFF"] * 4
    assert "Actuator acid_dosing did not switch OFF after 2 retries" in errors(caplog)


def test_at_night_a_heater_that_is_on_is_left_on(bench: Bench) -> None:
    bench.reading(is_day=False)
    bench.after(30)
    bench.commands()

    bench.state(seq=2, heater=True)

    assert bench.commands() == []


def test_an_unconfirmed_on_command_is_not_retried(bench: Bench) -> None:
    bench.reading()
    bench.plan(1, actuator_report(), fan=True)
    assert bench.commands() == ["FAN_ON"]
    bench.after(30)
    bench.commands()

    for seq in range(2, 8):
        bench.state(seq=seq)

    assert bench.commands() == []


def test_plans_are_ignored_while_the_sensors_are_down(
    bench: Bench, caplog: pytest.LogCaptureFixture
) -> None:
    bench.reading()
    bench.after(30)
    bench.commands()

    bench.plan(1, actuator_report(), fan=True)

    assert bench.commands() == []
    assert "Ignored plan for run run-1, seq 1: sensors down" in caplog.text


def test_the_first_new_reading_ends_the_safe_state(
    bench: Bench, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="executor")
    bench.reading(seq=1)
    bench.after(45)
    bench.commands()

    bench.reading(seq=2)
    bench.plan(2, actuator_report(seq=2), fan=True)

    assert bench.commands() == ["FAN_ON"]
    assert "Readings are back after 45 s; following plans again" in caplog.text


def test_a_second_silence_triggers_it_again(
    bench: Bench, caplog: pytest.LogCaptureFixture
) -> None:
    bench.reading(seq=1)
    bench.after(30)
    bench.reading(seq=2)
    bench.commands()
    bench.after(30)

    assert set(bench.commands()) == ALL_OFF_COMMANDS
    assert len(errors(caplog)) == 2


def test_start_checks_the_readings_periodically(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    received: dict[str, Any] = {}
    monkeypatch.setattr(
        executor_module,
        "run_until_stopped",
        lambda *args, **kwargs: received.update(kwargs),
    )

    bench.executor.start()

    assert received["check"] == bench.executor.check_readings


def test_what_the_planner_switched_on_stays_on_while_readings_arrive(
    bench: Bench,
) -> None:
    bench.reading(seq=1)
    bench.plan(1, actuator_report(), fan=True, heater=True)
    bench.commands()
    for seq in range(2, 8):
        bench.state(seq=seq, fan=True, heater=True)
        bench.reading(seq=seq)

    assert bench.commands() == []


def test_a_slow_knowledge_does_not_delay_the_safe_state(
    bench: Bench, caplog: pytest.LogCaptureFixture
) -> None:
    # Knowledge can take about 20 s to fail. If the sensors go down
    # meanwhile, the safe state must not wait for it, and the plan that was
    # waiting must not undo it.
    in_time: list[bool] = []

    class SlowKnowledge:
        def get_actuators(self) -> dict[str, Any]:
            check = threading.Thread(target=bench.after, args=(30,), daemon=True)
            check.start()
            check.join(timeout=2)
            in_time.append(not check.is_alive())
            return actuator_report()

    bench.reading()
    bench.plan(1, SlowKnowledge(), fan=True)

    assert in_time == [True]
    assert set(bench.commands()) == ALL_OFF_COMMANDS
    assert "Ignored plan for run run-1, seq 1: sensors down" in caplog.text

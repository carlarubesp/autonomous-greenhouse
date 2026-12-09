"""Characterization tests: they pin down what the executor does today
(v0.1.0 behaviour), so later changes can show what they change."""

import json
import logging
from typing import Any

import pytest
from conftest import FakeMessage, FakeMqttClient, actuator_report, load_service_module

executor_module = load_service_module("executor", "executor")

ALL_OFF = dict.fromkeys(
    (
        "heater",
        "fan",
        "sprinklers",
        "co2_injector",
        "water_pump",
        "acid_dosing",
        "base_dosing",
        "nutrient_dosing",
    ),
    False,
)


class FakeKnowledge:
    def __init__(self, run_id: str = "run-1", seq: int = 1, **actuators: bool):
        self.report: dict[str, Any] | None = actuator_report(
            run_id=run_id, seq=seq, **actuators
        )
        self.writes: list[Any] = []

    def get_actuators(self) -> dict[str, Any] | None:
        return self.report

    def set_actuators(self, report: dict[str, Any]) -> None:
        self.writes.append(report)


@pytest.fixture
def executor() -> Any:
    instance = executor_module.Executor()
    instance.client = FakeMqttClient()
    instance.knowledge = FakeKnowledge()
    return instance


def send_plan(executor: Any, seq: int = 1, **plan: bool) -> None:
    payload = {
        "run_id": "run-1",
        "seq": seq,
        "ts": "2026-12-08T10:00:02Z",
        "clock": seq,
        "plan": {**ALL_OFF, **plan},
        "reasons": [],
    }
    executor.on_message(
        None,
        None,
        FakeMessage("greenhouse/planner/plan", json.dumps(payload).encode()),
    )


def commands(executor: Any) -> list[str]:
    return [payload for _, payload in executor.client.published]


def test_a_plan_equal_to_the_current_state_sends_nothing(executor: Any) -> None:
    send_plan(executor)

    assert commands(executor) == []


def test_only_the_actuators_that_change_get_a_command(executor: Any) -> None:
    executor.knowledge = FakeKnowledge(fan=True)

    send_plan(executor, fan=True, heater=True)

    assert commands(executor) == ["HEATER_ON"]


def test_commands_go_to_the_actuator_commands_topic(executor: Any) -> None:
    send_plan(executor, heater=True, fan=True)

    assert executor.client.published == [
        ("greenhouse/actuators/commands", "HEATER_ON"),
        ("greenhouse/actuators/commands", "FAN_ON"),
    ]


def test_turning_off_sends_the_off_command(executor: Any) -> None:
    executor.knowledge = FakeKnowledge(water_pump=True)

    send_plan(executor)

    assert commands(executor) == ["WATER_PUMP_OFF"]


def test_the_executor_does_not_write_the_actuator_state(executor: Any) -> None:
    # Until ADR-0009 the executor wrote what it commanded to Knowledge, so a
    # lost command left it wrong. Now only the reported state is stored.
    send_plan(executor, heater=True)

    assert executor.knowledge.writes == []


@pytest.mark.parametrize(
    "knowledge",
    [FakeKnowledge(seq=0), FakeKnowledge(run_id="run-0", seq=99)],
    ids=["older tick", "another run"],
)
def test_a_stale_state_skips_the_plan(
    executor: Any, knowledge: FakeKnowledge, caplog: pytest.LogCaptureFixture
) -> None:
    executor.knowledge = knowledge

    send_plan(executor, seq=1, heater=True)

    assert commands(executor) == []
    assert "Skipped plan" in caplog.text


def test_no_state_yet_skips_the_plan(executor: Any) -> None:
    executor.knowledge.report = None

    send_plan(executor, heater=True)

    assert commands(executor) == []


# --- Confirmation of commands (QoS 1 and the reported state) --------------


def send_state(
    executor: Any, seq: int, run_id: str = "run-1", **actuators: bool
) -> None:
    report = actuator_report(run_id=run_id, seq=seq, **actuators)
    executor.on_message(
        None,
        None,
        FakeMessage("greenhouse/actuators/state", json.dumps(report).encode()),
    )


def test_commands_are_sent_with_qos_1(executor: Any) -> None:
    send_plan(executor, heater=True, fan=True)

    assert executor.client.qos == [1, 1]


def test_a_command_seen_in_the_next_state_is_confirmed(
    executor: Any, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="executor")
    send_plan(executor, seq=1, heater=True)
    for seq in range(2, 8):
        send_state(executor, seq, heater=True)

    assert commands(executor) == ["HEATER_ON"]
    assert "Confirmed: heater ON" in caplog.text


def test_a_command_not_seen_after_two_ticks_is_sent_again(executor: Any) -> None:
    send_plan(executor, seq=1, heater=True)

    send_state(executor, 2)  # one tick: still within the wait
    assert commands(executor) == ["HEATER_ON"]

    send_state(executor, 3)  # two ticks without the change
    assert commands(executor) == ["HEATER_ON", "HEATER_ON"]


def test_after_two_retries_the_executor_alerts_and_stops(
    executor: Any, caplog: pytest.LogCaptureFixture
) -> None:
    send_plan(executor, seq=1, heater=True)
    for seq in range(2, 12):
        send_state(executor, seq)

    assert commands(executor) == ["HEATER_ON"] * 3
    errors = [r.getMessage() for r in caplog.records if r.levelname == "ERROR"]
    assert errors == ["Actuator heater did not switch ON after 2 retries"]


def test_a_retry_that_works_is_confirmed(executor: Any) -> None:
    send_plan(executor, seq=1, heater=True)
    send_state(executor, 2)
    send_state(executor, 3)  # retry
    for seq in range(4, 10):
        send_state(executor, seq, heater=True)

    assert commands(executor) == ["HEATER_ON", "HEATER_ON"]


def test_a_new_plan_does_not_repeat_a_command_waiting_for_confirmation(
    executor: Any,
) -> None:
    send_plan(executor, seq=1, heater=True)
    executor.knowledge.report = actuator_report(seq=2)  # not applied yet
    send_plan(executor, seq=2, heater=True)

    assert commands(executor) == ["HEATER_ON"]


def test_a_plan_that_no_longer_wants_the_change_cancels_the_wait(
    executor: Any,
) -> None:
    send_plan(executor, seq=1, heater=True)
    executor.knowledge.report = actuator_report(seq=2)
    send_plan(executor, seq=2, heater=False)
    for seq in range(3, 10):
        send_state(executor, seq)

    assert commands(executor) == ["HEATER_ON"]


def test_a_restarted_simulator_cancels_the_wait(executor: Any) -> None:
    # The planner decides again for the new run; old commands are not chased.
    send_plan(executor, seq=1, heater=True)
    for seq in range(0, 8):
        send_state(executor, seq, run_id="run-2")

    assert commands(executor) == ["HEATER_ON"]

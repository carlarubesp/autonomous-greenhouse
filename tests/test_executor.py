"""Characterization tests: they pin down what the executor does today
(v0.1.0 behaviour), so later changes can show what they change."""

import json
from typing import Any

import pytest
from conftest import FakeMessage, FakeMqttClient, load_service_module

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
    def __init__(self, **actuators: bool) -> None:
        self.state = {**ALL_OFF, **actuators}
        self.updates: list[dict[str, bool]] = []

    def get_actuators(self) -> dict[str, bool]:
        return dict(self.state)

    def update_actuators(self, changes: dict[str, bool]) -> dict[str, bool]:
        self.updates.append(changes)
        self.state.update(changes)
        return dict(self.state)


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
    assert executor.knowledge.updates == []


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


def test_the_executor_writes_the_commanded_state_to_knowledge(
    executor: Any,
) -> None:
    # Known limitation (v0.1.0): Knowledge records what was commanded, not
    # what the actuators actually did, so a lost command leaves it wrong.
    send_plan(executor, heater=True)

    assert executor.knowledge.updates == [{"heater": True}]

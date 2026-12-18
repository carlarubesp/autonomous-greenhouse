"""An executor with a fake clock, broker and Knowledge, for the tests of the
safe state and the heater failsafe."""

import json
from types import SimpleNamespace
from typing import Any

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

"""The planner and the executor discard diagnoses and plans that arrive out
of order (ADR-0004), so a late message never undoes a newer decision."""

import json
from typing import Any

from conftest import (
    FakeMessage,
    FakeMqttClient,
    actuator_report,
    diagnosis,
    load_service_module,
)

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


def make_planner() -> Any:
    planner = load_service_module("planner", "planner").Planner()
    planner.client = FakeMqttClient()
    # A state newer than any diagnosis sent here, so none is skipped as stale.
    planner.get_actuators = lambda: actuator_report(seq=1000)
    return planner


def send_diagnosis(planner: Any, **overrides: Any) -> None:
    payload = json.dumps(diagnosis(**overrides)).encode()
    planner.on_message(None, None, FakeMessage("greenhouse/analyzer/command", payload))


def planned_seqs(planner: Any) -> list[tuple[str, int]]:
    plans = [json.loads(payload) for _, payload in planner.client.published]
    return [(p["run_id"], p["seq"]) for p in plans]


def test_the_planner_discards_an_older_diagnosis() -> None:
    planner = make_planner()

    for seq in (5, 4, 5, 6):
        send_diagnosis(planner, seq=seq)

    assert planned_seqs(planner) == [("run-1", 5), ("run-1", 6)]


def test_the_planner_follows_a_restarted_simulator() -> None:
    planner = make_planner()

    send_diagnosis(planner, run_id="run-1", seq=900)
    planner.get_actuators = lambda: actuator_report(run_id="run-2", seq=0)
    send_diagnosis(planner, run_id="run-2", seq=0)

    assert planned_seqs(planner) == [("run-1", 900), ("run-2", 0)]


def make_executor() -> Any:
    executor = load_service_module("executor", "executor").Executor()
    executor.client = FakeMqttClient()
    executor.get_actuators = lambda: actuator_report(seq=1000)
    return executor


def send_plan(executor: Any, seq: int, **plan: bool) -> None:
    payload = {
        "run_id": "run-1",
        "seq": seq,
        "ts": "2026-12-07T10:00:02Z",
        "clock": seq,
        "plan": {**ALL_OFF, **plan},
        "reasons": [],
    }
    executor.on_message(
        None,
        None,
        FakeMessage("greenhouse/planner/plan", json.dumps(payload).encode()),
    )


def test_the_executor_discards_an_older_plan() -> None:
    executor = make_executor()

    send_plan(executor, 10, heater=True)
    send_plan(executor, 9, fan=True)  # late: must not be executed

    assert executor.client.published == [("greenhouse/actuators/commands", "HEATER_ON")]

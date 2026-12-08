"""The monitor brings the actuator state reported by the simulator into
Knowledge (ADR-0009), the only place the planner and executor read it from."""

import json
from typing import Any
from unittest.mock import MagicMock

from conftest import FakeMessage, FakeMqttClient, actuator_report, load_service_module

STATE_TOPIC = "greenhouse/actuators/state"


def make_monitor() -> Any:
    monitor = load_service_module("monitor", "monitor").Monitor()
    monitor.client = FakeMqttClient()
    monitor.knowledge = MagicMock()
    return monitor


def test_the_monitor_stores_the_reported_actuator_state() -> None:
    monitor = make_monitor()
    report = actuator_report(seq=7, heater=True)

    monitor.on_message(
        None, None, FakeMessage(STATE_TOPIC, json.dumps(report).encode())
    )

    monitor.knowledge.set_actuators.assert_called_once_with(report)


def test_an_actuator_report_does_not_start_the_analyzer() -> None:
    monitor = make_monitor()
    payload = json.dumps(actuator_report()).encode()

    monitor.on_message(None, None, FakeMessage(STATE_TOPIC, payload))

    assert monitor.client.published == []


def test_an_invalid_actuator_report_is_discarded() -> None:
    monitor = make_monitor()

    monitor.on_message(None, None, FakeMessage(STATE_TOPIC, b'{"heater": true}'))

    assert monitor.knowledge.method_calls == []

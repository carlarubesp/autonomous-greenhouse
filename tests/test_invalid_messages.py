"""A malformed MQTT message must not stop a service.

An exception raised inside an on_message callback ends paho's network loop,
so one bad payload (broken JSON, missing fields, bytes that are not UTF-8, an
unknown command) used to stop the service until Docker restarted it, losing
its in-memory state. Now the message is logged and discarded, and the
service keeps handling the next ones.
"""

import json
import logging
from typing import Any
from unittest.mock import MagicMock

import pytest
from conftest import FakeMessage, FakeMqttClient, load_service_module, reading

NOT_UTF8 = b"\xff\xfe"
BAD_JSON = [b"", b"not json", b"{", b"{}", b'{"clock": 1}', NOT_UTF8]

DISCARDED = "Discarded invalid message"


def make(service: str, module: str, cls: str) -> Any:
    instance = getattr(load_service_module(service, module), cls)()
    instance.client = FakeMqttClient()
    instance.knowledge = MagicMock()
    return instance


def discarded(caplog: pytest.LogCaptureFixture) -> bool:
    return any(
        r.levelno == logging.WARNING and DISCARDED in r.getMessage()
        for r in caplog.records
    )


@pytest.mark.parametrize("payload", BAD_JSON)
def test_monitor_discards_an_invalid_reading(
    payload: bytes, caplog: pytest.LogCaptureFixture
) -> None:
    monitor = make("monitor", "monitor", "Monitor")

    monitor.on_message(None, None, FakeMessage("greenhouse/sensors/status", payload))

    assert monitor.client.published == []
    assert monitor.knowledge.method_calls == []
    assert discarded(caplog)


def test_monitor_still_handles_a_valid_reading() -> None:
    monitor = make("monitor", "monitor", "Monitor")
    payload = json.dumps(reading()).encode()

    monitor.on_message(None, None, FakeMessage("greenhouse/sensors/status", payload))

    monitor.knowledge.add_reading.assert_called_once_with(reading())
    assert monitor.client.published == [("greenhouse/monitor/command", "start")]


def test_analyzer_discards_a_command_that_is_not_utf8(
    caplog: pytest.LogCaptureFixture,
) -> None:
    analyzer = make("analyzer", "analyzer", "Analyzer")

    analyzer.on_message(None, None, FakeMessage("greenhouse/monitor/command", NOT_UTF8))

    assert analyzer.client.published == []
    assert analyzer.knowledge.method_calls == []
    assert discarded(caplog)


@pytest.mark.parametrize("payload", BAD_JSON)
def test_planner_discards_an_invalid_diagnosis(
    payload: bytes, caplog: pytest.LogCaptureFixture
) -> None:
    planner = make("planner", "planner", "Planner")

    planner.on_message(None, None, FakeMessage("greenhouse/analyzer/command", payload))

    assert planner.client.published == []
    assert planner.knowledge.method_calls == []
    assert discarded(caplog)


@pytest.mark.parametrize("payload", BAD_JSON)
def test_executor_discards_an_invalid_plan(
    payload: bytes, caplog: pytest.LogCaptureFixture
) -> None:
    executor = make("executor", "executor", "Executor")

    executor.on_message(None, None, FakeMessage("greenhouse/planner/plan", payload))

    assert executor.client.published == []
    assert executor.knowledge.method_calls == []
    assert discarded(caplog)


ACTUATOR_FIELDS = (
    "heater",
    "fan",
    "sprinklers",
    "co2_injector",
    "water_pump",
    "acid_dosing",
    "base_dosing",
    "nutrient_dosing",
)


@pytest.mark.parametrize("payload", [NOT_UTF8, b"LASER_ON", b"", b"heater_on"])
def test_simulator_discards_an_unknown_command(
    payload: bytes, caplog: pytest.LogCaptureFixture
) -> None:
    greenhouse = load_service_module("managed-resources", "greenhouse").Greenhouse()
    before = {name: getattr(greenhouse, name) for name in ACTUATOR_FIELDS}

    greenhouse.on_message(
        None, None, FakeMessage("greenhouse/actuators/commands", payload)
    )

    assert {name: getattr(greenhouse, name) for name in ACTUATOR_FIELDS} == before
    assert discarded(caplog)


def test_simulator_still_applies_a_valid_command() -> None:
    greenhouse = load_service_module("managed-resources", "greenhouse").Greenhouse()

    greenhouse.on_message(
        None, None, FakeMessage("greenhouse/actuators/commands", b"HEATER_ON")
    )

    assert greenhouse.heater is True

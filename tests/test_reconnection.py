"""Every service must (re)subscribe when it (re)connects to the broker.

Subscriptions made once after connect() are lost when the client reconnects
with a clean session, so each service subscribes in its on_connect callback.
"""

from typing import Any

import pytest
from conftest import FakeMqttClient, load_service_module
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.reasoncodes import ReasonCode

SUCCESS = ReasonCode(PacketTypes.CONNACK, "Success")
REFUSED = ReasonCode(PacketTypes.CONNACK, "Not authorized")

SERVICES = [
    (
        "monitor",
        "monitor",
        "Monitor",
        [
            [
                ("greenhouse/sensors/status", 0),
                ("greenhouse/actuators/state", 0),
                ("greenhouse/reset", 0),
            ]
        ],
    ),
    (
        "analyzer",
        "analyzer",
        "Analyzer",
        [[("greenhouse/monitor/command", 0), ("greenhouse/reset", 0)]],
    ),
    (
        "planner",
        "planner",
        "Planner",
        [[("greenhouse/analyzer/command", 0), ("greenhouse/reset", 0)]],
    ),
    (
        "executor",
        "executor",
        "Executor",
        [
            [
                ("greenhouse/planner/plan", 0),
                ("greenhouse/actuators/state", 0),
                ("greenhouse/sensors/status", 0),
                ("greenhouse/reset", 0),
            ]
        ],
    ),
    (
        "managed-resources",
        "greenhouse",
        "Greenhouse",
        [[("greenhouse/actuators/commands", 1)]],
    ),
]


def make_service(service: str, module: str, cls: str) -> Any:
    return getattr(load_service_module(service, module), cls)()


@pytest.mark.parametrize(("service", "module", "cls", "expected"), SERVICES)
def test_subscribes_on_every_successful_connection(
    service: str, module: str, cls: str, expected: list[Any]
) -> None:
    instance = make_service(service, module, cls)
    client = FakeMqttClient()

    instance.on_connect(client, None, None, SUCCESS, None)
    instance.on_connect(client, None, None, SUCCESS, None)  # after a reconnect

    assert client.subscriptions == expected + expected


@pytest.mark.parametrize(("service", "module", "cls", "expected"), SERVICES)
def test_does_not_subscribe_when_the_connection_is_refused(
    service: str, module: str, cls: str, expected: list[Any]
) -> None:
    instance = make_service(service, module, cls)
    client = FakeMqttClient()

    instance.on_connect(client, None, None, REFUSED, None)

    assert client.subscriptions == []

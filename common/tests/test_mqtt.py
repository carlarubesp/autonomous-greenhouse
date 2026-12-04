import paho.mqtt.client as mqtt

from greenhouse_common.config import Settings, Topics
from greenhouse_common.mqtt import connect, create_client


def test_client_uses_callback_api_v2() -> None:
    client = create_client()

    assert client.callback_api_version == mqtt.CallbackAPIVersion.VERSION2


def make_settings(port: int) -> Settings:
    topics = Topics(
        sensors_status="s",
        actuator_commands="a",
        monitor_command="m",
        analyzer_command="c",
        planner_plan="p",
        reset="r",
    )
    return Settings(
        mqtt_host="127.0.0.1",
        mqtt_port=port,
        knowledge_host="127.0.0.1",
        knowledge_port=5000,
        topics=topics,
    )


def test_client_reconnects_with_backoff_up_to_thirty_seconds() -> None:
    client = create_client()

    assert client._reconnect_min_delay == 1
    assert client._reconnect_max_delay == 30


def test_connect_does_not_fail_when_the_broker_is_down() -> None:
    # Port 1 has nothing listening: connecting must be left to the network
    # loop, which keeps retrying, instead of raising and stopping the service.
    client = create_client()

    connect(client, make_settings(port=1))

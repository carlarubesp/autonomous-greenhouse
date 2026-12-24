import dataclasses
import logging

import paho.mqtt.client as mqtt
import pytest

from greenhouse_common.config import Settings, Topics
from greenhouse_common.messages import Reading
from greenhouse_common.mqtt import connect, create_client, discard_invalid_messages


def test_client_uses_callback_api_v2() -> None:
    client = create_client()

    assert client.callback_api_version == mqtt.CallbackAPIVersion.VERSION2


def make_settings(port: int) -> Settings:
    topics = Topics(
        sensors_status="s",
        actuator_commands="a",
        actuator_state="as",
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


def test_connect_uses_the_credentials_of_the_settings() -> None:
    client = create_client()
    settings = dataclasses.replace(
        make_settings(port=1), mqtt_username="monitor", mqtt_password="secret"
    )

    connect(client, settings)

    assert client.username == "monitor"
    assert client.password == "secret"


def test_connect_without_credentials_is_anonymous() -> None:
    # A local broker without users (README, option B).
    client = create_client()

    connect(client, make_settings(port=1))

    assert client.username is None


class Message:
    topic = "t"
    payload = b""


def test_a_handler_that_succeeds_is_called_with_its_arguments() -> None:
    calls: list[tuple[object, ...]] = []

    @discard_invalid_messages(logging.getLogger("test"))
    def handler(*args: object) -> None:
        calls.append(args)

    message = Message()
    handler("client", "userdata", message)

    assert calls == [("client", "userdata", message)]


def test_an_invalid_message_is_logged_and_discarded(
    caplog: pytest.LogCaptureFixture,
) -> None:
    @discard_invalid_messages(logging.getLogger("test"))
    def handler(client: object, userdata: object, message: Message) -> None:
        Reading.model_validate_json(message.payload)

    handler(None, None, Message())

    [record] = caplog.records
    assert record.levelno == logging.WARNING
    assert "Discarded invalid message on t" in record.getMessage()


def test_an_unexpected_error_is_logged_with_its_traceback_and_swallowed(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # A bug or a failing dependency while handling one message must not end
    # the network loop either; the traceback goes to the logs.
    @discard_invalid_messages(logging.getLogger("test"))
    def handler(client: object, userdata: object, message: Message) -> None:
        raise RuntimeError("boom")

    handler(None, None, Message())

    [record] = caplog.records
    assert record.levelno == logging.ERROR
    assert record.exc_info is not None
    assert "t" in record.getMessage()

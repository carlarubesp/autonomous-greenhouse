"""MQTT client factory, connection and message-handler guard."""

import functools
import json
import logging
from collections.abc import Callable
from typing import Any

import paho.mqtt.client as mqtt
from pydantic import ValidationError

from greenhouse_common.config import Settings

RECONNECT_MIN_DELAY = 1
RECONNECT_MAX_DELAY = 30


def create_client() -> mqtt.Client:
    """Return a paho-mqtt client that uses the callback API version 2.

    When the connection drops, the network loop reconnects on its own,
    waiting between 1 and 30 seconds (doubling) between attempts. Services
    subscribe in their on_connect callback, so every reconnect restores
    their subscriptions.
    """
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    client.reconnect_delay_set(
        min_delay=RECONNECT_MIN_DELAY, max_delay=RECONNECT_MAX_DELAY
    )
    return client


def connect(client: mqtt.Client, settings: Settings) -> None:
    """Start connecting ``client`` to the broker in ``settings``.

    The connection is made by the network loop (``loop_start`` or
    ``loop_forever(retry_first_connection=True)``), which keeps retrying if
    the broker is not up yet instead of raising.
    """
    client.connect_async(settings.mqtt_host, settings.mqtt_port)


INVALID_MESSAGE_ERRORS = (UnicodeDecodeError, json.JSONDecodeError, ValidationError)

Handler = Callable[..., None]


def discard_invalid_messages(log: logging.Logger) -> Callable[[Handler], Handler]:
    """Decorate an ``on_message`` callback so one bad message cannot stop it.

    An exception raised inside a callback ends paho's network loop, and with
    it the service. With this guard:

    - an invalid payload (not UTF-8, broken JSON, or failing its message
      model) is logged as a warning and discarded;
    - any other error is logged with its traceback, and the message is
      discarded too.

    Either way the loop goes on with the next message. The message is the
    callback's last positional argument.
    """

    def decorate(handler: Handler) -> Handler:
        @functools.wraps(handler)
        def guarded(*args: Any) -> None:
            topic = getattr(args[-1], "topic", "?")
            try:
                handler(*args)
            except INVALID_MESSAGE_ERRORS as exc:
                log.warning("Discarded invalid message on %s: %s", topic, exc)
            except Exception:
                log.exception("Error handling a message on %s; discarded", topic)

        return guarded

    return decorate

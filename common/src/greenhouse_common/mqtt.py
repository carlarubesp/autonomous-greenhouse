"""MQTT client factory, connection and message-handler guard."""

import functools
import json
import logging
import threading
from collections.abc import Callable
from typing import Any

import paho.mqtt.client as mqtt
from pydantic import ValidationError

from greenhouse_common.config import Settings
from greenhouse_common.shutdown import on_shutdown

RECONNECT_MIN_DELAY = 1
RECONNECT_MAX_DELAY = 30

# Seconds between calls to the periodic check of ``run_until_stopped``.
CHECK_INTERVAL = 1.0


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
    the broker is not up yet instead of raising. It identifies itself with
    the user in ``settings``, if there is one.
    """
    if settings.mqtt_username is not None:
        client.username_pw_set(settings.mqtt_username, settings.mqtt_password)
    client.connect_async(settings.mqtt_host, settings.mqtt_port)


def run_until_stopped(
    client: mqtt.Client,
    settings: Settings,
    log: logging.Logger,
    stopping: threading.Event | None = None,
    check: Callable[[], None] | None = None,
) -> None:
    """Connect ``client`` and handle messages until SIGTERM or SIGINT.

    The network loop runs in paho's thread; the main thread only waits.
    The signal handler just sets ``stopping``. Then the main thread
    disconnects and stops the loop: ``loop_stop`` ends it even while it is
    still trying to reach the broker, where a ``disconnect`` alone can be
    undone by a late CONNACK.

    While it waits, the main thread calls ``check`` every CHECK_INTERVAL
    seconds, connected or not. An error in it is logged and the service goes
    on. ``check`` shares data with the message handlers, which run in paho's
    thread, so it needs a lock.
    """
    stopping = stopping or threading.Event()
    on_shutdown(stopping.set, log)
    connect(client, settings)
    client.loop_start()
    if check is None:
        stopping.wait()
    else:
        while not stopping.wait(CHECK_INTERVAL):
            try:
                check()
            except Exception:
                log.exception("Error in the periodic check")
    client.disconnect()
    client.loop_stop()
    log.info("Stopped.")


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

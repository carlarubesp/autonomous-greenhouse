"""MQTT client factory and connection."""

import paho.mqtt.client as mqtt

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

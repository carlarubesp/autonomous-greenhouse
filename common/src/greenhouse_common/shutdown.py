"""Stop a service cleanly on SIGTERM (docker stop) or SIGINT (Ctrl+C).

Python ignores SIGTERM when it runs as PID 1 in a container unless it
installs a handler, so without this Docker waits 10 s and kills the
service.
"""

import logging
import signal
from collections.abc import Callable
from types import FrameType


def on_shutdown(stop: Callable[[], None], log: logging.Logger) -> None:
    """Call ``stop`` when the process receives SIGTERM or SIGINT.

    ``stop`` runs in the main thread, between two Python instructions, so it
    should only ask the service to stop (disconnect the MQTT client, clear a
    flag) and let its main loop return.
    """

    def handle(signum: int, frame: FrameType | None) -> None:
        log.info("Received %s, shutting down", signal.Signals(signum).name)
        stop()

    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, handle)

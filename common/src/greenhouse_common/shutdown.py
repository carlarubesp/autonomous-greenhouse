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
    must only ask the service to stop (set an event, clear a flag) and let
    its main loop do the work.
    """

    def handle(signum: int, frame: FrameType | None) -> None:
        log.info("Received %s, shutting down", signal.Signals(signum).name)
        # A second signal gets the default handling, so a stop that hangs
        # can still be forced (a second Ctrl+C or docker stop).
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, signal.SIG_DFL)
        stop()

    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, handle)

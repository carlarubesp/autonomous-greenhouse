"""Services stop cleanly on SIGTERM (docker stop) and SIGINT (Ctrl+C)."""

import logging
import signal
from collections.abc import Iterator

import pytest

from greenhouse_common.shutdown import on_shutdown


@pytest.fixture(autouse=True)
def restore_handlers() -> Iterator[None]:
    saved = {sig: signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGINT)}
    # A harmless default, so a signal nobody handles fails the test instead
    # of killing pytest.
    for sig in saved:
        signal.signal(sig, lambda signum, frame: None)
    yield
    for sig, handler in saved.items():
        signal.signal(sig, handler)


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
def test_the_callback_runs_on_the_signal(sig: signal.Signals) -> None:
    calls: list[str] = []
    on_shutdown(lambda: calls.append("stop"), logging.getLogger("test"))

    signal.raise_signal(sig)

    assert calls == ["stop"]


def test_the_signal_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="test")
    on_shutdown(lambda: None, logging.getLogger("test"))

    signal.raise_signal(signal.SIGTERM)

    assert "Received SIGTERM, shutting down" in caplog.text

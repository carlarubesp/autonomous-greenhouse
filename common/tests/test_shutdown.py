"""Services stop cleanly on SIGTERM (docker stop) and SIGINT (Ctrl+C)."""

import logging
import signal
import threading
import time
from collections.abc import Iterator

import pytest

from greenhouse_common import mqtt
from greenhouse_common.config import Settings, Topics
from greenhouse_common.mqtt import create_client, run_until_stopped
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


def test_a_second_signal_is_left_to_the_default_handler() -> None:
    # If the clean stop hangs, a second Ctrl+C or docker stop still ends
    # the process.
    on_shutdown(lambda: None, logging.getLogger("test"))

    signal.raise_signal(signal.SIGTERM)

    assert signal.getsignal(signal.SIGTERM) is signal.SIG_DFL
    assert signal.getsignal(signal.SIGINT) is signal.SIG_DFL


def settings_for(port: int) -> Settings:
    topics = Topics("s", "a", "as", "m", "c", "p", "r")
    return Settings("127.0.0.1", port, "127.0.0.1", 5000, topics)


def test_a_service_stops_even_while_it_is_trying_to_reach_the_broker() -> None:
    # A real paho client against a port with nothing listening: it keeps
    # retrying. Before, a disconnect() during a connection attempt could be
    # overwritten when the broker answered, and the loop never ended.
    stopping = threading.Event()
    threading.Timer(0.5, stopping.set).start()

    start = time.monotonic()
    run_until_stopped(
        create_client(), settings_for(1), logging.getLogger("test"), stopping
    )

    assert time.monotonic() - start < 3


def test_the_periodic_check_runs_until_the_service_stops(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(mqtt, "CHECK_INTERVAL", 0.01)
    stopping = threading.Event()
    calls: list[int] = []

    def check() -> None:
        calls.append(1)
        if len(calls) == 3:
            stopping.set()
        # A failing check must not stop the service, nor the next checks.
        raise RuntimeError("boom")

    run_until_stopped(
        create_client(), settings_for(1), logging.getLogger("test"), stopping, check
    )

    assert len(calls) == 3
    assert "Error in the periodic check" in caplog.text

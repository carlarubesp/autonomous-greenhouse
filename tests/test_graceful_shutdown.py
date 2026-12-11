"""Every service stops cleanly on SIGTERM: it disconnects from the broker and
returns, instead of being killed by Docker after 10 s (exit code 137).

Python ignores SIGTERM when it runs as PID 1 in a container unless it
installs a handler, so `docker stop` used to wait for the timeout."""

import signal
from collections.abc import Iterator

import pytest
from conftest import FakeMqttClient, load_service_module

MQTT_SERVICES = [
    ("monitor", "monitor", "Monitor"),
    ("analyzer", "analyzer", "Analyzer"),
    ("planner", "planner", "Planner"),
    ("executor", "executor", "Executor"),
]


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


class SignalledClient(FakeMqttClient):
    """Receives SIGTERM as soon as its network loop starts, like a service
    that Docker stops while it runs."""

    def loop_start(self) -> None:
        super().loop_start()
        signal.raise_signal(signal.SIGTERM)

    def loop_forever(self, retry_first_connection: bool = False) -> None:
        raise AssertionError("services run the network loop in a thread")


@pytest.mark.parametrize(("service", "module", "cls"), MQTT_SERVICES)
def test_sigterm_stops_the_service(service: str, module: str, cls: str) -> None:
    instance = getattr(load_service_module(service, module), cls)()
    instance.client = SignalledClient()

    instance.start()  # returns once the signal has been handled

    assert instance.client.disconnected
    assert not instance.client.loop_running


def test_sigterm_ends_the_simulator_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = load_service_module("managed-resources", "greenhouse")
    client = FakeMqttClient()
    monkeypatch.setattr(mod, "create_client", lambda: client)
    monkeypatch.setattr(mod, "connect", lambda client, settings: None)
    ticks: list[int] = []

    def sleep(seconds: float) -> None:
        ticks.append(1)
        if len(ticks) == 3:
            signal.raise_signal(signal.SIGTERM)
        if len(ticks) > 10:
            raise RuntimeError("the simulator loop did not stop on SIGTERM")

    monkeypatch.setattr(mod.time, "sleep", sleep)
    greenhouse = mod.Greenhouse()

    greenhouse.start()  # returns instead of looping forever

    assert len(ticks) == 3
    assert client.disconnected
    assert not client.loop_running

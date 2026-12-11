"""Helpers to test the services, which are folders of scripts, not packages.

Each service reads its configuration and thresholds when it is imported, from
paths relative to its own folder. ``pytest_configure`` points those paths at the
repository files, and ``load_service_module`` imports a service module by file
path, under a unique module name, with its folder on ``sys.path`` so its
sibling imports work.
"""

import importlib.util
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


def pytest_configure(config: pytest.Config) -> None:
    # Before collection: test modules load services at import time.
    os.environ.setdefault("GREENHOUSE_CONFIG", str(REPO_ROOT / "greenhouse.conf"))
    os.environ.setdefault("GREENHOUSE_THRESHOLDS", str(REPO_ROOT / "thresholds.json"))


def load_service_module(service: str, module: str) -> ModuleType:
    """Import ``<service>/<module>.py`` as ``<service>_<module>``."""
    service_dir = REPO_ROOT / service
    name = f"{service.replace('-', '_')}_{module}"
    if name in sys.modules:
        return sys.modules[name]

    sys.path.insert(0, str(service_dir))
    try:
        spec = importlib.util.spec_from_file_location(
            name, service_dir / f"{module}.py"
        )
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(service_dir))
    return mod


class FakeMqttClient:
    """Records published messages and subscriptions instead of sending them."""

    def __init__(self) -> None:
        self.published: list[tuple[str, Any]] = []
        self.retained: list[str] = []
        self.qos: list[int] = []
        self.subscriptions: list[Any] = []

    def publish(
        self, topic: str, payload: Any = None, qos: int = 0, retain: bool = False
    ) -> None:
        self.published.append((topic, payload))
        self.qos.append(qos)
        if retain:
            self.retained.append(topic)

    def subscribe(self, topic: Any) -> None:
        self.subscriptions.append(topic)

    # Network loop and connection: recorded, nothing is sent.
    disconnected = False
    loop_running = False

    def disconnect(self) -> None:
        self.disconnected = True

    def loop_forever(self, retry_first_connection: bool = False) -> None:
        pass

    def connect_async(self, host: str, port: int) -> None:
        pass

    def loop_start(self) -> None:
        self.loop_running = True

    def loop_stop(self) -> None:
        self.loop_running = False


@dataclass
class FakeMessage:
    """The two fields of a paho-mqtt message that the services read."""

    topic: str
    payload: bytes


def reading(**overrides: Any) -> dict[str, Any]:
    """A sensor reading with every metric at its ideal daytime value."""
    base: dict[str, Any] = {
        "run_id": "run-1",
        "seq": 1,
        "ts": "2026-12-07T10:00:00Z",
        "clock": 1,
        "is_day": True,
        "temperature": 22.0,
        "relative_humidity": 70.0,
        "soil_humidity": 40.0,
        "co2": 800.0,
        "ph": 6.0,
        "conductivity": 2.0,
    }
    base.update(overrides)
    return base


def diagnosis(**overrides: Any) -> dict[str, Any]:
    """A diagnosis of ``reading(**overrides)`` with no findings."""
    last = reading(**overrides)
    return {
        "run_id": last["run_id"],
        "seq": last["seq"],
        "ts": "2026-12-07T10:00:01Z",
        "clock": last["clock"],
        "is_day": last["is_day"],
        "reading": last,
        "alarm": False,
        "symptoms": [],
        "trends": {},
    }


ALL_OFF: dict[str, bool] = dict.fromkeys(
    (
        "heater",
        "fan",
        "sprinklers",
        "co2_injector",
        "water_pump",
        "acid_dosing",
        "base_dosing",
        "nutrient_dosing",
    ),
    False,
)


def actuator_report(
    *, run_id: str = "run-1", seq: int = 1, **actuators: bool
) -> dict[str, Any]:
    """The actuator state of tick ``seq``: everything off but ``actuators``."""
    return {
        "run_id": run_id,
        "seq": seq,
        "ts": "2026-12-07T10:00:00Z",
        "actuators": {**ALL_OFF, **actuators},
    }


@pytest.fixture
def make_reading() -> Callable[..., dict[str, Any]]:
    return reading

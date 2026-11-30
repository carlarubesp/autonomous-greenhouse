"""Helpers to test the services, which are folders of scripts, not packages.

Each service reads its configuration and thresholds when it is imported, from
paths relative to its own folder. The fixtures point those paths at the
repository files and load a service module by file path, under a unique
module name, with its folder on ``sys.path`` so its sibling imports work.
"""

import importlib.util
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session", autouse=True)
def repository_config() -> Iterator[None]:
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("GREENHOUSE_CONFIG", str(REPO_ROOT / "greenhouse.conf"))
        mp.setenv("GREENHOUSE_THRESHOLDS", str(REPO_ROOT / "thresholds.json"))
        yield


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
    """Records published messages instead of sending them."""

    def __init__(self) -> None:
        self.published: list[tuple[str, Any]] = []

    def publish(self, topic: str, payload: Any = None) -> None:
        self.published.append((topic, payload))


def reading(**overrides: Any) -> dict[str, Any]:
    """A sensor reading with every metric at its ideal daytime value."""
    base: dict[str, Any] = {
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


@pytest.fixture
def make_reading() -> Callable[..., dict[str, Any]]:
    return reading

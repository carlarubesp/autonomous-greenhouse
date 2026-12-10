"""Knowledge keeps the latest actuator state reported by the managed resource
(ADR-0009): it is replaced as a whole, never patched by the executor."""

from typing import Any

import pytest
from conftest import actuator_report, load_service_module
from fastapi import HTTPException

from greenhouse_common.messages import ActuatorReport

knowledge = load_service_module("knowledge", "knowledge")


@pytest.fixture(autouse=True)
def empty_knowledge(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(knowledge, "actuator_report", None)


def stored() -> Any:
    return knowledge.get_actuators().model_dump(mode="json")


def test_there_is_no_actuator_state_before_the_first_report() -> None:
    with pytest.raises(HTTPException) as error:
        knowledge.get_actuators()

    assert error.value.status_code == 404


def test_a_report_replaces_the_whole_state() -> None:
    knowledge.set_actuators(
        ActuatorReport.model_validate(actuator_report(seq=1, fan=True))
    )
    knowledge.set_actuators(
        ActuatorReport.model_validate(actuator_report(seq=2, heater=True))
    )

    assert stored() == actuator_report(seq=2, heater=True)


def test_health_answers_ok() -> None:
    # Used by the Docker healthcheck: other services wait until it answers.
    assert knowledge.health() == {"status": "ok"}

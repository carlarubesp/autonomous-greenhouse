"""Knowledge keeps the latest actuator state reported by the managed resource
(ADR-0009): it is replaced as a whole, never patched by the executor."""

import logging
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


def test_health_is_served_on_get_health() -> None:
    # The Docker healthcheck calls this exact path; renaming it would leave
    # Knowledge unhealthy and every other service waiting.
    assert any(
        route.path == "/health" and "GET" in route.methods
        for route in knowledge.app.routes
    )


def access_record(path: str, status: int = 200) -> logging.LogRecord:
    """An access-log record shaped like uvicorn's."""
    return logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        "",
        0,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:40000", "GET", path, "1.1", status),
        None,
    )


def test_successful_health_checks_are_left_out_of_the_access_log() -> None:
    # Docker calls /health every few seconds; logging each call would bury
    # the useful lines.
    assert not logging.getLogger("uvicorn.access").filter(access_record("/health"))


def test_other_requests_and_failed_health_checks_stay_in_the_access_log() -> None:
    access = logging.getLogger("uvicorn.access")

    assert access.filter(access_record("/short-term"))
    assert access.filter(access_record("/healthcare"))
    assert access.filter(access_record("/thresholds?from=/health"))
    assert access.filter(access_record("/health", status=500))

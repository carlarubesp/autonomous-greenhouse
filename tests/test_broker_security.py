"""The broker asks for a user, and each user can only use its own topics.

Mosquitto does not report what the ACL denies: the client gets a normal
answer and the broker logs nothing. A missing permission would leave a
service silent with no error, so these tests compare ``mosquitto.acl`` with
the topics that the code of each service really uses.
"""

import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest
from conftest import REPO_ROOT, FakeMqttClient, load_service_module
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.reasoncodes import ReasonCode

from greenhouse_common.config import load_settings

# user: (folder, module, class)
SERVICES = {
    "monitor": ("monitor", "monitor", "Monitor"),
    "analyzer": ("analyzer", "analyzer", "Analyzer"),
    "planner": ("planner", "planner", "Planner"),
    "executor": ("executor", "executor", "Executor"),
    "simulator": ("managed-resources", "greenhouse", "Greenhouse"),
}
USERS = {*SERVICES, "operator", "healthcheck"}
TOPICS = load_settings(REPO_ROOT / "greenhouse.conf", env={}).topics


def acl() -> dict[str, set[tuple[str, str]]]:
    """{user: {(access, topic)}} from ``mosquitto.acl``."""
    rules: dict[str, set[tuple[str, str]]] = {}
    user = "(anyone)"
    for line in (REPO_ROOT / "mosquitto.acl").read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        keyword, rest = line.split(maxsplit=1)
        if keyword == "user":
            user = rest
            rules[user] = set()
        else:
            assert keyword == "topic", f"rule not understood by this test: {line}"
            access, topic = rest.split(maxsplit=1)
            rules.setdefault(user, set()).add((access, topic))
    return rules


def subscribed(service: str) -> set[str]:
    folder, module, cls = SERVICES[service]
    instance = getattr(load_service_module(folder, module), cls)()
    client = FakeMqttClient()
    instance.on_connect(
        client, None, None, ReasonCode(PacketTypes.CONNACK, "Success"), None
    )
    return {topic for topics in client.subscriptions for topic, _ in topics}


def published(service: str) -> set[str]:
    folder, _, _ = SERVICES[service]
    source = "\n".join(p.read_text() for p in (REPO_ROOT / folder).glob("*.py"))
    calls = re.findall(r"\.publish\(\s*([\w.]+)", source)
    assert calls, f"{service} publishes nothing?"
    assert all(call.startswith("topics.") for call in calls), calls
    return {getattr(TOPICS, call.removeprefix("topics.")) for call in calls}


def test_there_is_one_user_per_service_plus_operator_and_healthcheck() -> None:
    assert set(acl()) == USERS


@pytest.mark.parametrize("service", SERVICES)
def test_a_service_can_use_exactly_the_topics_it_uses(service: str) -> None:
    expected = {("read", t) for t in subscribed(service)}
    expected |= {("write", t) for t in published(service)}

    assert acl()[service] == expected


def test_only_the_executor_and_the_operator_command_the_actuators() -> None:
    writers = {
        user
        for user, rules in acl().items()
        for access, topic in rules
        if access in ("write", "readwrite")
        and topic in (TOPICS.actuator_commands, "greenhouse/#", "#")
    }

    assert writers == {"executor", "operator"}


def test_the_healthcheck_can_only_read_the_uptime() -> None:
    assert acl()["healthcheck"] == {("read", "$SYS/broker/uptime")}


def test_the_broker_refuses_anonymous_clients_on_its_only_listener() -> None:
    lines = (REPO_ROOT / "mosquitto.conf").read_text().splitlines()

    assert "allow_anonymous false" in lines
    assert [line for line in lines if line.startswith("listener")] == [
        "listener 1883 0.0.0.0"
    ]


# --- Passwords --------------------------------------------------------------

PASSWORDS = {f"MQTT_{user.upper()}_PASSWORD" for user in USERS}


def compose_service(name: str) -> str:
    text = (REPO_ROOT / "docker-compose.yml").read_text()
    match = re.search(rf"^  {name}:\n(.*?)(?=^  \w|^\w)", text, re.M | re.S)
    assert match, name
    return match.group(1)


def test_compose_has_no_default_passwords() -> None:
    text = (REPO_ROOT / "docker-compose.yml").read_text()
    used = re.findall(r"(?<!\$)\$\{(MQTT_\w+_PASSWORD)(.*?)\}", text)

    assert {name for name, _ in used} == PASSWORDS
    assert all(rest.startswith(":?") for _, rest in used), used


@pytest.mark.parametrize("service", SERVICES)
def test_each_service_gets_its_own_user_and_only_its_password(service: str) -> None:
    block = compose_service(service)

    assert f"MQTT_USERNAME: {service}\n" in block
    names = re.findall(r"\$\{(MQTT_\w+_PASSWORD)", block)
    assert names == [f"MQTT_{service.upper()}_PASSWORD"]


def test_the_broker_gets_every_password() -> None:
    names = re.findall(r"\$\{(MQTT_\w+_PASSWORD)", compose_service("mosquitto"))

    assert set(names) == PASSWORDS


def test_the_env_example_lists_every_password_empty() -> None:
    lines = (REPO_ROOT / ".env.example").read_text().splitlines()

    assert {line for line in lines if "PASSWORD" in line and line[0] != "#"} == {
        f"{name}=" for name in PASSWORDS
    }


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A folder with only what ``make env`` needs."""
    (tmp_path / "scripts").mkdir()
    shutil.copy(REPO_ROOT / "scripts/make-env.sh", tmp_path / "scripts")
    shutil.copy(REPO_ROOT / ".env.example", tmp_path)
    return tmp_path


def make_env(project: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [project / "scripts/make-env.sh"], capture_output=True, text=True, timeout=10
    )


def variables(project: Path) -> dict[str, str]:
    lines = (project / ".env").read_text().splitlines()
    return dict(line.split("=", 1) for line in lines if line and line[0] != "#")


def test_make_env_creates_random_passwords(project: Path) -> None:
    result = make_env(project)

    assert result.returncode == 0, result.stderr
    values = variables(project)
    passwords = {values[name] for name in PASSWORDS}
    assert len(passwords) == len(PASSWORDS)  # all different
    assert all(re.fullmatch(r"[0-9a-f]{48}", p) for p in passwords)
    assert values["LOG_LEVEL"] == "INFO"  # the rest is kept
    assert stat.S_IMODE((project / ".env").stat().st_mode) == 0o600
    assert not passwords & set(result.stdout.split())  # never printed


def test_make_env_keeps_a_complete_env(project: Path) -> None:
    make_env(project)
    before = (project / ".env").read_text()

    result = make_env(project)

    assert result.returncode == 0
    assert (project / ".env").read_text() == before


def test_make_env_says_what_an_existing_env_lacks(project: Path) -> None:
    content = "LOG_LEVEL=DEBUG\nMQTT_MONITOR_PASSWORD=mine\nMQTT_PLANNER_PASSWORD=\n"
    (project / ".env").write_text(content)

    result = make_env(project)

    assert result.returncode == 1
    assert (project / ".env").read_text() == content
    missing = set(re.findall(r"MQTT_\w+_PASSWORD", result.stderr))
    assert missing == PASSWORDS - {"MQTT_MONITOR_PASSWORD"}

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
            assert user not in rules, f"two blocks for {user}"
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


def test_the_operator_can_use_every_greenhouse_topic() -> None:
    assert acl()["operator"] == {("readwrite", "greenhouse/#")}


def test_the_healthcheck_can_only_read_the_uptime() -> None:
    assert acl()["healthcheck"] == {("read", "$SYS/broker/uptime")}


def test_the_broker_asks_for_users_and_applies_the_acl() -> None:
    lines = (REPO_ROOT / "mosquitto.conf").read_text().splitlines()

    # Exactly this: without acl_file every user could command the actuators.
    assert {line for line in lines if line and line[0] != "#"} == {
        "allow_anonymous false",
        "password_file /run/mosquitto/passwd",
        "acl_file /run/mosquitto/acl",
        "listener 1883 0.0.0.0",
    }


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


def password_settings(service: str) -> set[tuple[str, str]]:
    """{(variable in the container, variable of .env)}."""
    pattern = r"^      (\w+): \$\{(MQTT_\w+_PASSWORD):\?"
    return set(re.findall(pattern, compose_service(service), re.M))


@pytest.mark.parametrize("service", SERVICES)
def test_each_service_gets_its_own_user_and_only_its_password(service: str) -> None:
    assert f"      MQTT_USERNAME: {service}\n" in compose_service(service)
    assert password_settings(service) == {
        ("MQTT_PASSWORD", f"MQTT_{service.upper()}_PASSWORD")
    }


def test_the_broker_gets_every_password() -> None:
    assert password_settings("mosquitto") == {(name, name) for name in PASSWORDS}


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
    output = result.stdout + result.stderr
    assert not any(p in output for p in passwords)  # never printed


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


@pytest.mark.parametrize("value", ["abc:def", '"quoted"', "with space", "a$b"])
def test_make_env_reports_a_password_the_broker_would_refuse(
    project: Path, value: str
) -> None:
    make_env(project)
    env = re.sub(
        r"MQTT_PLANNER_PASSWORD=.*",
        lambda _: f"MQTT_PLANNER_PASSWORD={value}",
        (project / ".env").read_text(),
    )
    (project / ".env").write_text(env)

    result = make_env(project)

    assert result.returncode == 1
    assert re.findall(r"MQTT_\w+_PASSWORD", result.stderr) == ["MQTT_PLANNER_PASSWORD"]


# --- Start of the broker ----------------------------------------------------


def start_broker(
    tmp_path: Path, **passwords: str
) -> tuple[subprocess.CompletedProcess[str], Path]:
    """Run ``start-broker.sh`` with the commands of the image replaced by ones
    that do nothing. Returns the result and the folder it writes to."""
    commands = tmp_path / "bin"
    commands.mkdir()
    for name in ("mosquitto_passwd", "mosquitto", "chown", "cp"):
        (commands / name).write_text(f'#!/bin/sh\necho "{name} $*"\n')
        (commands / name).chmod(0o755)
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    env = {
        "PATH": f"{commands}:/usr/bin:/bin",
        "BROKER_RUN_DIR": str(run_dir),
        **{name: f"pw-{name.lower()}" for name in PASSWORDS},
        **passwords,
    }
    result = subprocess.run(
        ["sh", REPO_ROOT / "scripts/start-broker.sh"],
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
    )
    return result, run_dir


def test_the_broker_starts_with_every_user_and_the_acl(tmp_path: Path) -> None:
    result, run_dir = start_broker(tmp_path)

    assert result.returncode == 0, result.stderr
    assert set((run_dir / "passwd").read_text().splitlines()) == {
        f"{user}:pw-mqtt_{user}_password" for user in USERS
    }
    assert result.stdout.splitlines() == [
        f"mosquitto_passwd -U {run_dir}/passwd",
        f"cp /mosquitto/config/mosquitto.acl {run_dir}/acl",
        f"chown -R mosquitto:mosquitto {run_dir}",
        "mosquitto -c /mosquitto/config/mosquitto.conf",
    ]


@pytest.mark.parametrize("value", ["", "abc:def", " abc", "a b", "a\nb"])
def test_the_broker_does_not_start_with_a_password_it_would_change(
    tmp_path: Path, value: str
) -> None:
    # mosquitto_passwd keeps only "abc" of "abc:def", without a warning.
    result, _ = start_broker(tmp_path, MQTT_PLANNER_PASSWORD=value)

    assert result.returncode == 1
    assert "MQTT_PLANNER_PASSWORD" in result.stderr
    assert "mosquitto" not in result.stdout
    assert not value or value not in result.stderr

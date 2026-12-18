import threading
import time

from greenhouse_common.config import load_settings
from greenhouse_common.knowledge import KnowledgeClient
from greenhouse_common.log import setup_logging
from greenhouse_common.messages import (
    ACTUATORS,
    ActuatorReport,
    Plan,
    Reading,
    command_for,
)
from greenhouse_common.mqtt import (
    create_client,
    discard_invalid_messages,
    run_until_stopped,
)
from greenhouse_common.ordering import SequenceGuard, is_current
from tracker import MAX_RETRIES, CommandTracker
from watchdog import READINGS_TIMEOUT, ReadingsWatchdog

log = setup_logging("executor")
settings = load_settings()
topics = settings.topics

MQTT_TOPICS = [
    (topics.planner_plan, 0),
    (topics.actuator_state, 0),
    (topics.sensors_status, 0),
    (topics.reset, 0),
]

# Commands are delivered at least once; sending one twice is harmless.
COMMAND_QOS = 1


def on_off(desired):
    return "ON" if desired else "OFF"


class Executor:
    def __init__(self, clock=time.monotonic):
        self.client = create_client()
        self.knowledge = KnowledgeClient(settings.knowledge_url)
        self.order = SequenceGuard()
        self.tracker = CommandTracker()
        self.watchdog = ReadingsWatchdog(clock)
        # Messages are handled in paho's thread and the watchdog is checked
        # in the main one. Never held during a request to Knowledge, which
        # can take about 20 s to fail and would delay the safe state.
        self.lock = threading.Lock()

    def on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            log.error("Connection refused: %s", reason_code)
            return
        log.info("Connected to broker.")
        # Subscribe here, not once after connect(): a reconnect starts a
        # clean session and would lose the subscriptions.
        client.subscribe(MQTT_TOPICS)

    @discard_invalid_messages(log)
    def on_message(self, client, userdata, message):
        if message.topic == topics.planner_plan:
            plan = Plan.model_validate_json(message.payload)
            if not self.order.accept(plan.run_id, plan.seq):
                log.warning(
                    "Discarded out-of-order plan: run %s, seq %s",
                    plan.run_id,
                    plan.seq,
                )
                return
            self.execute(plan.model_dump())

        elif message.topic == topics.actuator_state:
            report = ActuatorReport.model_validate_json(message.payload)
            with self.lock:
                self.verify(report.model_dump())
                if self.watchdog.tripped:
                    self.hold_safe_state(report.model_dump())

        elif message.topic == topics.sensors_status:
            reading = Reading.model_validate_json(message.payload)
            with self.lock:
                silence = self.watchdog.feed(
                    reading.run_id, reading.seq, reading.is_day
                )
            if silence is not None:
                log.warning(
                    "Readings are back after %.0f s; following plans again", silence
                )

        elif message.topic == topics.reset:
            log.info("Executor received reset.")

    def get_actuators(self):
        return self.knowledge.get_actuators()

    def execute(self, payload):
        plan = payload.get("plan", {})
        if not plan:
            return

        report = self.get_actuators()
        if not is_current(report, payload["run_id"], payload["seq"]):
            log.warning(
                "Skipped plan for run %s, seq %s: no actuator state of that tick "
                "yet (have %s)",
                payload["run_id"],
                payload["seq"],
                report and (report["run_id"], report["seq"]),
            )
            return

        # Knowledge is not updated here: the simulator reports what the
        # actuators really did on the next tick (ADR-0009).
        current = report["actuators"]

        with self.lock:
            # Checked after asking Knowledge: the sensors may have gone down
            # in the meantime.
            if self.watchdog.tripped:
                log.warning(
                    "Ignored plan for run %s, seq %s: sensors down",
                    payload["run_id"],
                    payload["seq"],
                )
                return
            self.apply(plan, current, payload["run_id"], payload["seq"])

    def apply(self, plan, current, run_id, seq):
        """Send the commands that take the actuators to the plan."""
        for actuator, desired in plan.items():
            if actuator not in ACTUATORS:
                continue
            desired = bool(desired)
            if not self.tracker.needs_command(
                actuator, desired, current.get(actuator, False)
            ):
                continue

            cmd = self.send(actuator, desired)
            self.tracker.sent(actuator, desired, run_id, seq)
            log.info("Executed: %s", cmd)

    def send(self, actuator, desired):
        cmd = command_for(actuator, desired)
        self.client.publish(topics.actuator_commands, cmd, qos=COMMAND_QOS)
        return cmd

    def verify(self, report):
        """Check the pending commands against the state of a tick."""
        outcome = self.tracker.check(report)
        for actuator, desired in outcome.confirmed:
            log.info("Confirmed: %s %s", actuator, on_off(desired))
        for actuator, desired, attempt in outcome.resend:
            log.warning(
                "Actuator %s did not switch %s; sending again (retry %s of %s)",
                actuator,
                on_off(desired),
                attempt,
                MAX_RETRIES,
            )
            self.send(actuator, desired)
        for actuator, desired in outcome.failed:
            log.error(
                "Actuator %s did not switch %s after %s retries",
                actuator,
                on_off(desired),
                MAX_RETRIES,
            )

    def check_readings(self):
        """Switch to the safe state if readings have stopped (ADR-0010)."""
        with self.lock:
            if not self.watchdog.check():
                return
            log.error(
                "Sensors down: no new reading for %.0f s. Switching to the safe state",
                READINGS_TIMEOUT,
            )
            self.tracker.cancel()
            # Sent whatever the last reported state: it may be old too.
            for actuator in self.watchdog.must_be_off():
                self.send(actuator, False)

    def hold_safe_state(self, report):
        """Switch off again what shows as on while the sensors are down."""
        for actuator in self.watchdog.must_be_off():
            current = report["actuators"][actuator]
            if self.tracker.needs_command(actuator, False, current):
                cmd = self.send(actuator, False)
                self.tracker.sent(actuator, False, report["run_id"], report["seq"])
                log.warning("Safe state: %s", cmd)

    def start(self):
        self.client.on_connect = self.on_connect
        self.client.on_message = self.on_message
        run_until_stopped(self.client, settings, log, check=self.check_readings)


if __name__ == "__main__":
    executor = Executor()
    executor.start()

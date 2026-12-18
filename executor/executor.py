import threading
import time

from greenhouse_common.config import load_settings, load_thresholds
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
from heater import HeaterGuard, Phase, heater_durations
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
        self.heater = HeaterGuard(load_thresholds(), heater_durations(), clock)
        # Last reported actuator state, for the commands of the failsafes.
        self.last_report = None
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
                self.last_report = report.model_dump()
                self.verify(self.last_report)
                self.hold_off(self.last_report)

        elif message.topic == topics.sensors_status:
            reading = Reading.model_validate_json(message.payload)
            with self.lock:
                new, silence = self.watchdog.feed(
                    reading.run_id, reading.seq, reading.is_day
                )
                if silence is not None:
                    self.heater.silence_ended()
                    log.warning(
                        "Readings are back after %.0f s; following plans again",
                        silence,
                    )
                if new:
                    self.check_temperature(reading)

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
            if self.heater.overheated and plan.get("heater"):
                log.warning(
                    "Plan wanted the heater ON above the alarm maximum; keeping it OFF"
                )
                plan = {**plan, "heater": False}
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
        """Switch to the safe state if readings have stopped (ADR-0010), and
        cycle the heater while they do not come back (ADR-0011)."""
        with self.lock:
            if self.watchdog.check():
                self.enter_safe_state()
            if self.watchdog.tripped:
                self.cycle_heater()

    def enter_safe_state(self):
        log.error(
            "Sensors down: no new reading for %.0f s. Switching to the safe state",
            READINGS_TIMEOUT,
        )
        must_be_off = self.watchdog.must_be_off()
        # The cycle is set up first, so a failure while sending cannot leave
        # the heater without a limit.
        self.heater.silence_started(
            False if "heater" in must_be_off else self.heater_state()
        )
        self.tracker.cancel()
        # Sent whatever the last reported state: it may be old too.
        for actuator in must_be_off:
            self.send(actuator, False)

    def heater_state(self):
        """Whether the heater is on as far as the executor knows: None if no
        report has arrived, or if a heater command has not shown in one yet."""
        if self.last_report is None or "heater" in self.tracker.pending:
            return None
        return self.last_report["actuators"]["heater"]

    def cycle_heater(self):
        """Without readings, switch the heater on and off by time (ADR-0011)."""
        on = self.heater.tick()
        if on is None:
            return
        durations = self.heater.durations
        if on:
            log.warning(
                "Heater rest over, still no readings: switching it ON for %.0f s",
                durations.max_on,
            )
        elif self.heater.phase is Phase.RESTING:
            log.warning(
                "Heater on for %.0f s without readings: switching it OFF for %.0f s",
                durations.max_on,
                durations.rest,
            )
        else:
            log.warning(
                "Heater may have been on for %.0f s without readings: switching it "
                "OFF until they are back",
                durations.max_on,
            )
        self.command_heater(on)

    def check_temperature(self, reading):
        """Force the heater off above the alarm maximum (ADR-0011)."""
        limit = self.heater.alarm_max(reading.is_day)
        change = self.heater.check_temperature(reading.temperature, reading.is_day)
        if change is True:
            log.error(
                "Temperature %s above the alarm maximum %s: heater forced OFF",
                reading.temperature,
                limit,
            )
            self.command_heater(False)
        elif change is False:
            log.warning(
                "Temperature %s back at or below the alarm maximum %s",
                reading.temperature,
                limit,
            )

    def command_heater(self, on):
        """Send a heater command now, replacing any command being chased."""
        self.tracker.pending.pop("heater", None)
        self.send("heater", on)
        report = self.last_report
        if report is not None:
            self.tracker.sent("heater", on, report["run_id"], report["seq"])

    def hold_off(self, report):
        """Switch off again what must be off and shows as on: everything of
        the safe state while the sensors are down, and the heater while the
        failsafe wants it off."""
        must_be_off = self.watchdog.must_be_off() if self.watchdog.tripped else []
        if self.heater.must_be_off and "heater" not in must_be_off:
            must_be_off.append("heater")
        for actuator in must_be_off:
            current = report["actuators"][actuator]
            if self.tracker.needs_command(actuator, False, current):
                cmd = self.send(actuator, False)
                self.tracker.sent(actuator, False, report["run_id"], report["seq"])
                log.warning("Failsafe: %s", cmd)

    def start(self):
        self.client.on_connect = self.on_connect
        self.client.on_message = self.on_message
        run_until_stopped(self.client, settings, log, check=self.check_readings)


if __name__ == "__main__":
    executor = Executor()
    executor.start()

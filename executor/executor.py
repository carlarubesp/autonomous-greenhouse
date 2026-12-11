from greenhouse_common.config import load_settings
from greenhouse_common.knowledge import KnowledgeClient
from greenhouse_common.log import setup_logging
from greenhouse_common.messages import ACTUATORS, ActuatorReport, Plan, command_for
from greenhouse_common.mqtt import connect, create_client, discard_invalid_messages
from greenhouse_common.ordering import SequenceGuard, is_current
from greenhouse_common.shutdown import on_shutdown
from tracker import MAX_RETRIES, CommandTracker

log = setup_logging("executor")
settings = load_settings()
topics = settings.topics

MQTT_TOPICS = [
    (topics.planner_plan, 0),
    (topics.actuator_state, 0),
    (topics.reset, 0),
]

# Commands are delivered at least once; sending one twice is harmless.
COMMAND_QOS = 1


def on_off(desired):
    return "ON" if desired else "OFF"


class Executor:
    def __init__(self):
        self.client = create_client()
        self.knowledge = KnowledgeClient(settings.knowledge_url)
        self.order = SequenceGuard()
        self.tracker = CommandTracker()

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
            self.verify(report.model_dump())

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

        for actuator, desired in plan.items():
            if actuator not in ACTUATORS:
                continue
            desired = bool(desired)
            if not self.tracker.needs_command(
                actuator, desired, current.get(actuator, False)
            ):
                continue

            cmd = self.send(actuator, desired)
            self.tracker.sent(actuator, desired, payload["run_id"], payload["seq"])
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

    def start(self):
        self.client.on_connect = self.on_connect
        self.client.on_message = self.on_message
        # On SIGTERM, disconnecting makes loop_forever return.
        on_shutdown(self.client.disconnect, log)
        connect(self.client, settings)
        self.client.loop_forever(retry_first_connection=True)
        log.info("Stopped.")


if __name__ == "__main__":
    executor = Executor()
    executor.start()

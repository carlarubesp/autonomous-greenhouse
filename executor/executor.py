from greenhouse_common.config import load_settings
from greenhouse_common.knowledge import KnowledgeClient
from greenhouse_common.log import setup_logging
from greenhouse_common.messages import ACTUATORS, Plan, command_for
from greenhouse_common.mqtt import connect, create_client, discard_invalid_messages
from greenhouse_common.ordering import SequenceGuard

log = setup_logging("executor")
settings = load_settings()
topics = settings.topics

MQTT_TOPICS = [(topics.planner_plan, 0), (topics.reset, 0)]


class Executor:
    def __init__(self):
        self.client = create_client()
        self.knowledge = KnowledgeClient(settings.knowledge_url)
        self.order = SequenceGuard()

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

        elif message.topic == topics.reset:
            log.info("Executor received reset.")

    def get_actuators(self):
        return self.knowledge.get_actuators()

    def update_actuators(self, changes):
        return self.knowledge.update_actuators(changes)

    def execute(self, payload):
        plan = payload.get("plan", {})
        if not plan:
            return

        current = self.get_actuators()
        changes = {}

        for actuator, desired in plan.items():
            if actuator not in ACTUATORS:
                continue
            desired = bool(desired)
            if current.get(actuator, False) == desired:
                continue

            cmd = command_for(actuator, desired)
            self.client.publish(topics.actuator_commands, cmd)
            changes[actuator] = desired
            log.info("Executed: %s", cmd)

        if not changes:
            return

        self.update_actuators(changes)

    def start(self):
        self.client.on_connect = self.on_connect
        self.client.on_message = self.on_message
        connect(self.client, settings)
        self.client.loop_forever(retry_first_connection=True)


if __name__ == "__main__":
    executor = Executor()
    executor.start()

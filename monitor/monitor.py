from greenhouse_common.config import load_settings
from greenhouse_common.knowledge import KnowledgeClient
from greenhouse_common.log import setup_logging
from greenhouse_common.messages import ActuatorReport, Reading
from greenhouse_common.mqtt import connect, create_client, discard_invalid_messages
from greenhouse_common.shutdown import on_shutdown

log = setup_logging("monitor")
settings = load_settings()
topics = settings.topics

MQTT_TOPICS = [
    (topics.sensors_status, 0),
    (topics.actuator_state, 0),
    (topics.reset, 0),
]


class Monitor:
    def __init__(self):
        self.client = create_client()
        self.knowledge = KnowledgeClient(settings.knowledge_url)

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
        msg = message.payload.decode("utf-8")

        if message.topic == topics.sensors_status:
            self.insert_sensors_info(msg)
            log.debug("Sensors info inserted")
            self.command_analyzer()

        elif message.topic == topics.actuator_state:
            report = ActuatorReport.model_validate_json(message.payload)
            self.knowledge.set_actuators(report.model_dump())

        elif message.topic == topics.reset:
            self.reset_knowledge()
            log.info("Knowledge reset")

    def command_analyzer(self):
        self.client.publish(topics.monitor_command, "start")
        log.debug("Commanded Analyzer to start analyzing")

    def insert_sensors_info(self, sensors_info):
        reading = Reading.model_validate_json(sensors_info)
        self.knowledge.add_reading(reading.model_dump())
        log.debug("Reading: %s", sensors_info)

    def reset_knowledge(self):
        self.knowledge.reset_short_term()
        log.info("Knowledge reset")

    def start(self):
        self.client.on_connect = self.on_connect
        self.client.on_message = self.on_message

        # On SIGTERM, disconnecting makes loop_forever return.
        on_shutdown(self.client.disconnect, log)
        connect(self.client, settings)
        self.client.loop_forever(retry_first_connection=True)
        log.info("Stopped.")


if __name__ == "__main__":
    monitor = Monitor()
    monitor.start()

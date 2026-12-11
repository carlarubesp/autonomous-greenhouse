import random
import time
import uuid

from calculate_metrics import CalculateMetrics
from greenhouse_common.config import load_settings
from greenhouse_common.log import setup_logging
from greenhouse_common.messages import (
    ACTUATORS,
    ActuatorCommand,
    ActuatorReport,
    Reading,
    utc_now,
)
from greenhouse_common.mqtt import connect, create_client, discard_invalid_messages
from greenhouse_common.shutdown import on_shutdown

log = setup_logging("simulator")
settings = load_settings()
topics = settings.topics

# Seed for reproducibility
random.seed(42)

# Simulated time of day: 1 tick = 1 minute, from 0 to 1439.
MINUTES_PER_DAY = 1440
NIGHT_STARTS = 720  # minutes 0-719 are day, 720-1439 are night


class Greenhouse:
    def __init__(self):
        # Metrics
        self.temperature = 20.0
        self.rel_humidity = 70.0
        self.soil_humidity = 40.0
        self.co2 = 800.0
        self.ph = 6.0
        self.conductivity = 2.0

        # Internal clock (1 tick = 1 minute)
        self.clock = 0
        self.is_day = True

        # Stamp of the readings (ADR-0004): a new run_id on every start, and
        # a sequence number that is 0 for the first reading and never wraps.
        self.run_id = uuid.uuid4().hex
        self.seq = -1

        # Actuators
        self.heater = False
        self.fan = False
        self.sprinklers = False
        self.co2_injector = False
        self.water_pump = False
        self.acid_dosing = False
        self.base_dosing = False
        self.nutrient_dosing = False

    def on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            log.error("Connection refused: %s", reason_code)
            return
        log.info("Connected to broker.")
        # Subscribe here so a reconnect restores the subscription.
        # QoS 1: the broker delivers each command at least once.
        client.subscribe([(topics.actuator_commands, 1)])

    def on_disconnect(
        self, client, userdata, disconnect_flags, reason_code, properties
    ):
        if reason_code.is_failure:
            log.warning("Unexpected disconnection.")
        else:
            log.info("Disconnected successfully.")

    @discard_invalid_messages(log)
    def on_message(self, client, userdata, msg):
        topic = msg.topic

        if topic == topics.actuator_commands:
            self.apply_action(msg.payload.decode("utf-8"))

    def next(self):
        # Advance to the next minute, then simulate it with its own profile.
        self.seq += 1
        self.clock = (self.clock + 1) % MINUTES_PER_DAY
        self.is_day = self.clock < NIGHT_STARTS

        self.temperature = CalculateMetrics.change_temperature(
            self.temperature, self.is_day, self.heater, self.fan
        )
        self.rel_humidity = CalculateMetrics.change_rel_humidity(
            self.rel_humidity, self.is_day, self.heater, self.sprinklers
        )
        self.soil_humidity = CalculateMetrics.change_soil_humidity(
            self.soil_humidity, self.heater, self.sprinklers, self.water_pump
        )
        self.co2 = CalculateMetrics.change_co2(
            self.co2, self.is_day, self.fan, self.co2_injector
        )
        self.ph = CalculateMetrics.change_ph(
            self.ph, self.acid_dosing, self.base_dosing
        )
        self.conductivity = CalculateMetrics.change_conductivity(
            self.conductivity, self.nutrient_dosing, self.water_pump
        )

    def read_sensors(self):
        return {
            "run_id": self.run_id,
            "seq": self.seq,
            "ts": utc_now(),
            "clock": self.clock,
            "is_day": self.is_day,
            "temperature": round(self.temperature, 2),
            "relative_humidity": round(self.rel_humidity, 2),
            "soil_humidity": round(self.soil_humidity, 2),
            "co2": round(self.co2, 2),
            "ph": round(self.ph, 2),
            "conductivity": round(self.conductivity, 2),
        }

    def report_actuators(self):
        """The real state of the actuators during this tick (ADR-0009)."""
        return {
            "run_id": self.run_id,
            "seq": self.seq,
            "ts": utc_now(),
            "actuators": {name: getattr(self, name) for name in ACTUATORS},
        }

    def tick(self, client):
        """Simulate one minute and publish what happened in it.

        The actuator state goes first and retained, so the planner and the
        executor find it in Knowledge by the time the reading is analysed,
        and a service that (re)connects gets the latest one at once.
        """
        self.next()
        report = ActuatorReport.model_validate(self.report_actuators())
        client.publish(topics.actuator_state, report.model_dump_json(), retain=True)
        reading = Reading.model_validate(self.read_sensors())
        client.publish(topics.sensors_status, reading.model_dump_json())

    def apply_action(self, action):
        if action == ActuatorCommand.HEATER_ON:
            self.heater = True
        elif action == ActuatorCommand.HEATER_OFF:
            self.heater = False

        elif action == ActuatorCommand.FAN_ON:
            self.fan = True
        elif action == ActuatorCommand.FAN_OFF:
            self.fan = False

        elif action == ActuatorCommand.SPRINKLERS_ON:
            self.sprinklers = True
        elif action == ActuatorCommand.SPRINKLERS_OFF:
            self.sprinklers = False

        elif action == ActuatorCommand.WATER_PUMP_ON:
            self.water_pump = True
        elif action == ActuatorCommand.WATER_PUMP_OFF:
            self.water_pump = False

        elif action == ActuatorCommand.CO2_ON:
            self.co2_injector = True
        elif action == ActuatorCommand.CO2_OFF:
            self.co2_injector = False

        elif action == ActuatorCommand.ACID_DOSING_ON:
            self.acid_dosing = True
        elif action == ActuatorCommand.ACID_DOSING_OFF:
            self.acid_dosing = False

        elif action == ActuatorCommand.BASE_DOSING_ON:
            self.base_dosing = True
        elif action == ActuatorCommand.BASE_DOSING_OFF:
            self.base_dosing = False

        elif action == ActuatorCommand.NUTRIENT_ON:
            self.nutrient_dosing = True
        elif action == ActuatorCommand.NUTRIENT_OFF:
            self.nutrient_dosing = False

        else:
            log.warning("Discarded invalid message: unknown command %r", action)

    def start(self):
        client = create_client()
        client.on_connect = self.on_connect
        client.on_disconnect = self.on_disconnect
        client.on_message = self.on_message

        running = True

        def stop():
            nonlocal running
            running = False

        on_shutdown(stop, log)
        connect(client, settings)
        client.loop_start()

        while running:
            self.tick(client)
            time.sleep(0.5)

        client.disconnect()
        client.loop_stop()
        log.info("Stopped.")


if __name__ == "__main__":
    simulator = Greenhouse()
    simulator.start()

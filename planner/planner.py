from greenhouse_common.config import load_settings, load_thresholds
from greenhouse_common.knowledge import KnowledgeClient
from greenhouse_common.log import setup_logging
from greenhouse_common.messages import ActuatorState, Diagnosis, Plan, utc_now
from greenhouse_common.mqtt import connect, create_client, discard_invalid_messages
from greenhouse_common.ordering import SequenceGuard, is_current
from greenhouse_common.shutdown import on_shutdown

log = setup_logging("planner")
settings = load_settings()
topics = settings.topics

MQTT_TOPICS = [(topics.analyzer_command, 0), (topics.reset, 0)]

thresholds = load_thresholds()


class Planner:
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
        if message.topic == topics.analyzer_command:
            diagnosis = Diagnosis.model_validate_json(message.payload)
            if not self.order.accept(diagnosis.run_id, diagnosis.seq):
                log.warning(
                    "Discarded out-of-order diagnosis: run %s, seq %s",
                    diagnosis.run_id,
                    diagnosis.seq,
                )
                return
            self.build_plan(diagnosis.model_dump())

        elif message.topic == topics.reset:
            log.info("Planner received reset.")

    def get_actuators(self):
        return self.knowledge.get_actuators()

    def apply_hysteresis(self, current_state, value, limits, increases):
        low, high = limits["secure"]
        ideal = limits["ideal"]

        if increases:
            if current_state:
                return value < ideal
            else:
                return value < low
        else:
            if current_state:
                return value > ideal
            else:
                return value > high

    def consider(
        self, actuator, metric_name, value, limits, increases, plan, claimed, reasons
    ):
        if actuator in claimed:
            return

        previous = plan[actuator]
        desired = self.apply_hysteresis(previous, value, limits, increases)
        plan[actuator] = desired
        claimed.add(actuator)

        if desired != previous:
            reasons.append(
                f"{metric_name}={value:.2f} -> {actuator} {'ON' if desired else 'OFF'}"
            )

    def build_plan(self, diagnosis):
        reading = diagnosis["reading"]
        is_day = reading["is_day"]

        report = self.get_actuators()
        if not is_current(report, diagnosis["run_id"], diagnosis["seq"]):
            log.warning(
                "Skipped plan for run %s, seq %s: no actuator state of that tick "
                "yet (have %s)",
                diagnosis["run_id"],
                diagnosis["seq"],
                report and (report["run_id"], report["seq"]),
            )
            return

        plan = dict(report["actuators"])
        claimed = set()
        reasons = []

        temp = reading["temperature"]
        temp_limits = thresholds["temperature"]["day" if is_day else "night"]
        self.consider(
            "heater",
            "temperature",
            temp,
            temp_limits,
            increases=True,
            plan=plan,
            claimed=claimed,
            reasons=reasons,
        )
        self.consider(
            "fan",
            "temperature",
            temp,
            temp_limits,
            increases=False,
            plan=plan,
            claimed=claimed,
            reasons=reasons,
        )

        ph = reading["ph"]
        self.consider(
            "acid_dosing",
            "ph",
            ph,
            thresholds["ph"],
            increases=False,
            plan=plan,
            claimed=claimed,
            reasons=reasons,
        )
        self.consider(
            "base_dosing",
            "ph",
            ph,
            thresholds["ph"],
            increases=True,
            plan=plan,
            claimed=claimed,
            reasons=reasons,
        )

        sh = reading["soil_humidity"]
        sh_limits = thresholds["soil_humidity"]
        self.consider(
            "water_pump",
            "soil_humidity",
            sh,
            sh_limits,
            increases=True,
            plan=plan,
            claimed=claimed,
            reasons=reasons,
        )
        self.consider(
            "sprinklers",
            "soil_humidity",
            sh,
            sh_limits,
            increases=True,
            plan=plan,
            claimed=claimed,
            reasons=reasons,
        )

        rh = reading["relative_humidity"]
        rh_limits = thresholds["relative_humidity"]
        self.consider(
            "sprinklers",
            "relative_humidity",
            rh,
            rh_limits,
            increases=True,
            plan=plan,
            claimed=claimed,
            reasons=reasons,
        )

        co2 = reading["co2"]
        co2_limits = thresholds["co2"]
        self.consider(
            "co2_injector",
            "co2",
            co2,
            co2_limits,
            increases=True,
            plan=plan,
            claimed=claimed,
            reasons=reasons,
        )

        ce = reading["conductivity"]
        ce_limits = thresholds["conductivity"]
        self.consider(
            "nutrient_dosing",
            "conductivity",
            ce,
            ce_limits,
            increases=True,
            plan=plan,
            claimed=claimed,
            reasons=reasons,
        )

        payload = Plan(
            run_id=diagnosis["run_id"],
            seq=diagnosis["seq"],
            ts=utc_now(),
            clock=diagnosis["clock"],
            plan=ActuatorState.model_validate(plan),
            reasons=reasons,
        )
        self.client.publish(topics.planner_plan, payload.model_dump_json())
        if reasons:
            log.info("Plan at clock %s: %s", diagnosis["clock"], reasons)
        else:
            log.debug("Plan at clock %s: no changes", diagnosis["clock"])

    def start(self):
        self.client.on_connect = self.on_connect
        self.client.on_message = self.on_message
        # On SIGTERM, disconnecting makes loop_forever return.
        on_shutdown(self.client.disconnect, log)
        connect(self.client, settings)
        self.client.loop_forever(retry_first_connection=True)
        log.info("Stopped.")


if __name__ == "__main__":
    plan = Planner()
    plan.start()

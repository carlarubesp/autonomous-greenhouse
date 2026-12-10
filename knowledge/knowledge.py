import logging

import uvicorn
from fastapi import FastAPI, HTTPException

from greenhouse_common.config import load_settings, load_thresholds
from greenhouse_common.messages import ActuatorReport, Reading

settings = load_settings()

app = FastAPI(title="Knowledge")


class _SkipHealthChecks(logging.Filter):
    """Keep Docker's periodic, successful GET /health out of the access log.

    uvicorn logs (client, method, path, http_version, status); a failing
    health check, or any other path, is still logged.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) == 5:
            path, status = args[2], args[4]
            return not (path == "/health" and status == 200)
        return True


logging.getLogger("uvicorn.access").addFilter(_SkipHealthChecks())

thresholds = load_thresholds()

short_term_memory: list[Reading] = []
# Latest actuator state reported by the managed resource (ADR-0009).
actuator_report: ActuatorReport | None = None


@app.get("/health")
def health() -> dict[str, str]:
    """Liveness check for Docker: the service is up and answering."""
    return {"status": "ok"}


@app.get("/thresholds")
def get_thresholds():
    return thresholds


@app.post("/sensors")
def update_sensors(information: Reading):
    short_term_memory.append(information)
    if len(short_term_memory) > 20:
        short_term_memory.pop(0)
    return short_term_memory


@app.get("/short-term")
def get_short_term_memory():
    return short_term_memory


@app.put("/actuators")
def set_actuators(report: ActuatorReport) -> None:
    global actuator_report
    actuator_report = report


@app.get("/actuators")
def get_actuators() -> ActuatorReport:
    if actuator_report is None:
        raise HTTPException(status_code=404, detail="No actuator state yet")
    return actuator_report


@app.post("/short-term/reset")
def reset():
    short_term_memory.clear()


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=settings.knowledge_port)

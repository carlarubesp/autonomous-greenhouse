# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.3.0] - 2026-12-24

Robustness: the system survives lost messages, restarts, dead sensors and
invalid data, and the broker asks for a password. How the planner decides is
unchanged from 0.2.0.

### Changed

- **Breaking (deployment):** the broker no longer accepts anonymous clients
  (ADR-0012). Run `make env` once to create `.env` with random passwords;
  Docker Compose does not start without them. Each service has its own user,
  limited to its topics; `operator` can use every `greenhouse/` topic.
- **Breaking (deployment):** the unused websockets listener (port 8001) is
  removed.
- **Breaking (MQTT messages):** `run_id`, `seq` and `ts` are required in
  readings, diagnoses and plans.
- **Breaking (MQTT messages):** a reading with a NaN or infinite value is
  invalid and is discarded with a warning.
- **Breaking (Knowledge API):** the actuator state comes from the simulator,
  not from the executor (ADR-0009). The simulator publishes it every tick on
  `greenhouse/actuators/state` (retained, before the reading, with the
  reading's `run_id` and `seq`); the monitor stores it with
  `PUT /actuators`, which replaces it whole; `GET /actuators` returns that
  report, or 404 before the first one. `POST /actuators` is removed. New
  topic `actuator_state` in `greenhouse.conf`.
- The planner and the executor act only on the actuator state of their tick
  or a later one of the same run; otherwise they skip the tick with a
  warning.
- Actuator commands are sent and received with MQTT QoS 1 (at least once).

### Fixed

- Services subscribe in `on_connect`, so they keep receiving messages after
  the broker restarts or the connection drops (subscriptions were made once
  and lost on reconnect).
- Services start even if the broker is not up yet, and reconnect with a
  growing delay (1 to 30 s) instead of crashing.
- The simulator's `on_connect` and `on_disconnect` callbacks were defined
  but never registered.
- An invalid MQTT message (broken JSON, missing fields, bytes that are not
  UTF-8, an unknown actuator command) is logged as a warning and discarded;
  it used to raise inside the callback and stop the service. Any other error
  while handling a message is logged with its traceback, and the service
  goes on with the next message.
- Requests to Knowledge time out (2 s to connect, 3 s to answer) instead of
  waiting forever. Failed connections are retried up to three times; reads
  are also retried on timeouts and 502/503/504. New readings are never
  retried, so they cannot be stored twice. An error status now raises instead
  of being returned as if it were data.
- The simulator clock runs from 0 to 1439 and night starts at minute 720, as
  documented; it ran from 1 to 1440 and reported day at minute 720. Each
  minute is now simulated with its own day or night profile. The analyzer
  also computes the twenty-minute average at minute 0 (midnight).
- Knowledge could believe an actuator was on when it was off (or the other
  way round) after a lost command or a simulator restart, and the executor
  then never sent the command that would fix it. Knowledge now holds the
  state the simulator reports.

### Added

- Readings, diagnoses and plans carry `run_id` (a new id each time the
  simulator starts), `seq` (the reading's position in the run, from 0, never
  wrapping) and `ts` (UTC timestamp, ISO 8601), as decided in ADR-0004.
  Diagnoses and plans carry the `run_id` and `seq` of their reading.
- The planner and the executor discard, with a warning, diagnoses and plans
  that arrive out of order (not newer than the last one from the same run).
  After a simulator restart they follow the new run; late messages from the
  previous run are discarded.
- Characterization tests for the simulator: clock, readings, actuator
  commands and the physics formulas.
- Characterization tests for the executor.
- ADR-0009: the managed resource is the source of truth for actuator state.
- The executor checks every command against the actuator state the simulator
  reports. If the change does not show within two ticks, it sends the command
  again, up to twice, and then logs an error (`Actuator heater did not switch
  ON after 2 retries`). A new plan does not repeat a command that is still
  waiting for confirmation.
- Healthchecks in `docker-compose.yml`: the broker is healthy once a client
  can subscribe to it, and Knowledge once `GET /health` answers (new
  endpoint; successful checks are left out of the access log). Services
  start only when what they depend on is healthy (`depends_on` with
  `condition: service_healthy`). Docker only reports an unhealthy service;
  it does not restart it.
- Services stop cleanly on SIGTERM (`docker stop`) and SIGINT (Ctrl+C): they
  log the signal, disconnect from the broker and exit with code 0. Python
  ignored SIGTERM as PID 1 in the container, so `docker compose stop` waited
  10 s per service and then killed it (exit code 137).
- Safe state when readings stop (ADR-0010). After 30 s without a new valid
  reading the executor logs an error and switches every actuator off, except
  the heater, which at night keeps its state. It ignores plans until a new
  reading arrives. It needs only the broker, not the rest of the loop.
- Heater failsafe (ADR-0011). Above the alarm maximum (32 °C by day, 22 °C
  at night) the executor logs an error and switches the heater off, and
  plans cannot switch it on until the temperature is back. Without readings,
  a heater that was on goes through cycles of 10 min on and 20 min off
  (`HEATER_MAX_ON_SECONDS`, `HEATER_REST_SECONDS`).

## [0.2.0] - 2026-12-04

Foundations for the redesign: reproducible builds, tooling, tests, CI and
published images. The control behaviour is unchanged from 0.1.0.

### Added

- Architecture Decision Records in `docs/adr/` (ADR-0001 to ADR-0008).
- Contribution guide, pull request template and issue templates.
- This changelog.
- uv workspace: a `pyproject.toml` per service and a single `uv.lock` with
  pinned versions of every dependency.
- Development tooling: ruff (lint and format), mypy (types) and pre-commit
  hooks that run them on every commit.
- Shared `greenhouse-common` package with settings, topics, thresholds, the
  MQTT client factory, a Knowledge REST client and logging set-up, with unit
  tests (pytest).
- `LOG_LEVEL` environment variable (default `INFO`).
- Characterization tests for the analyzer and the planner, which pin down the
  v0.1.0 behaviour (including known limitations) before it changes.
- Testing rules in `CONTRIBUTING.md`: test-driven development for new or
  changed behaviour, characterization tests before refactoring.
- Shared message models (`greenhouse_common.messages`): `Reading`,
  `ActuatorState`, `ActuatorUpdate`, `Diagnosis`, `Plan` and the
  `ActuatorCommand` enum. Every service builds and parses its MQTT and
  Knowledge messages through them.
- Continuous integration with GitHub Actions: lockfile, lint, format, types
  and tests on the whole repository, and a build of every Docker image, on
  each pull request and push to `main`.
- Multi-architecture images (`linux/amd64`, `linux/arm64`) published to
  GitHub Container Registry: `:edge` from `main`, `:X.Y.Z`, `:X.Y` and
  `:latest` from releases. `compose.ghcr.yml` runs the system from them.
- `Makefile` with the common tasks (`make help`) and `.env.example`.

### Changed

- Docker images install dependencies with `uv sync --frozen`, so builds are
  reproducible. The build context is now the repository root.
- Local run instructions use `uv sync` and `uv run`.
- MQTT clients use the paho-mqtt callback API version 2 (the deprecated
  version 1 warning is gone from the logs).
- Every service uses the shared package instead of its own copy of the
  configuration loading, and logs with `logging` instead of `print`. Service
  logs now appear in `docker compose logs` (they were stuck in the stdout
  buffer); per-reading messages are at debug level.
- The `[topics]` section of `greenhouse.conf` lists the topics actually used.
- Images are multi-stage and run as an unprivileged user; uv is no longer
  shipped in them (about 205 MB instead of 299 MB).
- MQTT JSON payloads are serialized by Pydantic, without spaces after
  separators. The content is unchanged.

### Removed

- Per-service `requirements.txt` and `.dockerignore` files, replaced by the
  workspace manifests and a root `.dockerignore`.
- Unused `requests` dependency of the simulator.
- Knowledge's own `ReadSensors` and `UpdateActuators` models, replaced by the
  shared ones.

## [0.1.0] - 2026-09-29

Course project for *Autonomous Systems* (Università degli Studi dell'Aquila).

### Added

- Greenhouse simulator with six metrics and eight actuators.
- MAPE-K services: Monitor, Analyzer, Planner, Executor and Knowledge.
- MQTT for control and a REST API (FastAPI) for shared state.
- Hysteresis-based planning with a priority hierarchy.
- Docker Compose setup for the whole stack.
- Design considerations document (`docs/design.typ`).

[Unreleased]: https://github.com/carlarubesp/autonomous-greenhouse/compare/v0.3.0...HEAD
[0.3.0]: https://github.com/carlarubesp/autonomous-greenhouse/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/carlarubesp/autonomous-greenhouse/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/carlarubesp/autonomous-greenhouse/releases/tag/v0.1.0

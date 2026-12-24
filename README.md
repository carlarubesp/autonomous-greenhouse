# Autonomous Greenhouse

[![CI](https://github.com/carlarubesp/autonomous-greenhouse/actions/workflows/ci.yml/badge.svg)](https://github.com/carlarubesp/autonomous-greenhouse/actions/workflows/ci.yml)

An autonomous greenhouse controller built on the MAPE-K loop. It monitors
six environmental metrics, detects critical states and trends, and uses
actuators to keep the plants alive.

## Overview

The system simulates a greenhouse environment:
1. The **Monitor** reads sensor data and the real actuator state from the
   simulator and forwards them to the knowledge base.
2. The **Analyzer** evaluates the current state every minute. If any
   metric reaches an alarm threshold, it acts immediately. Otherwise,
   it performs a full evaluation every 20 simulated minutes.
3. The **Planner** decides which actuators to turn on or off, applying
   hysteresis to avoid thrashing and a priority hierarchy to resolve
   conflicts between metrics.
4. The **Executor** applies the plan to the actuators via MQTT and checks
   each command against the state the simulator reports on the next ticks,
   sending it again (up to twice) if it did not take effect. If no new
   reading arrives for 30 s, it switches everything off by itself, except
   the heater at night (ADR-0010). The heater is switched off above the
   alarm maximum whatever the plan says, and without readings it goes
   through cycles of 10 min on and 20 min off (ADR-0011).
5. The **Knowledge** base holds the shared state: sensor readings,
   actuator state, metric thresholds and aggregated logs.

## Architecture

The MAPE-K loop is implemented as five independent services that
communicate in two ways:
- **MQTT**: the control plane. All MAPE-K components subscribe to
  topics under the `greenhouse/...` name.
- **HTTP REST**: the data plane. A FastAPI service exposes the
  knowledge base through endpoints such as `/short-term`, `/actuators`
  and `/logs`, used for reads and writes.

## Tech stack

- **Python 3**: language used across all components
- **Eclipse Mosquitto**: MQTT broker for the control plane
- **FastAPI + Uvicorn**: REST API for the knowledge base
- **Pydantic**: data validation
- **uv**: dependency management, with versions pinned in `uv.lock`
- **Docker + Docker Compose**: containerization and orchestration

## How to run

### Option A — Docker (recommended)

```bash
make env                    # once: creates .env with random broker passwords
docker compose up --build
```

This starts the broker, the knowledge base, and all five MAPE-K
components on a single bridge network. Configuration files
(`greenhouse.conf` and `thresholds.json`) are mounted as volumes, so
they can be edited without rebuilding the images.

Logs go to `docker compose logs`. Set `LOG_LEVEL=DEBUG` to also see every
reading and every unchanged plan:

```bash
LOG_LEVEL=DEBUG docker compose up
```

Each service has its own broker user, which can only use its topics
(ADR-0012). To look at the messages or send a reset, use `operator`:

```bash
set -a; . ./.env; set +a
mosquitto_sub -u operator -P "$MQTT_OPERATOR_PASSWORD" -t 'greenhouse/#' -v
mosquitto_pub -u operator -P "$MQTT_OPERATOR_PASSWORD" -t greenhouse/reset -m reset
```

To stop everything:

```bash
docker compose down
```

The `Makefile` wraps the usual commands: `make up`, `make down`,
`make logs`, `make check` (everything CI runs) and `make help` for the full
list. Defaults such as `LOG_LEVEL` can be set in a `.env` file (see
`.env.example`).

### Option A2 — Published images (amd64 and arm64)

Every release publishes the images to GitHub Container Registry for
`linux/amd64` and `linux/arm64`, so the system also runs on a Raspberry Pi
without building anything:

```bash
git clone https://github.com/carlarubesp/autonomous-greenhouse.git
cd autonomous-greenhouse
make env                            # once: random broker passwords
make up-ghcr                        # latest release
GREENHOUSE_TAG=edge make up-ghcr    # current main
```

### Option B — Local

1. Install Mosquitto and start it:

   ```bash
   sudo apt install mosquitto mosquitto-clients
   sudo systemctl start mosquitto
   ```

   This broker has no users and only accepts connections from this machine.
   For one with users, set `MQTT_USERNAME` and `MQTT_PASSWORD` in each
   terminal.

2. Install [uv](https://docs.astral.sh/uv/) and the dependencies of all
   services (versions are pinned in `uv.lock`):

   ```bash
   curl -LsSf https://astral.sh/uv/install.sh | sh
   uv sync --all-packages
   ```

3. Start each component in its own terminal, in this order:

   ```bash
   # Terminal 1 — knowledge base
   cd knowledge && uv run uvicorn knowledge:app --host 0.0.0.0 --port 5000

   # Terminal 2 — monitor
   cd monitor && uv run python monitor.py

   # Terminal 3 — analyzer
   cd analyzer && uv run python analyzer.py

   # Terminal 4 — planner
   cd planner && uv run python planner.py

   # Terminal 5 — executor
   cd executor && uv run python executor.py

   # Terminal 6 — simulator
   cd managed-resources && uv run python greenhouse.py
   ```

## Components
| Component | Role | Communication |
|---|---|---|
| `managed-resources/` | Simulates sensors and actuators | MQTT (publish), MQTT (subscribe) |
| `monitor/` | Ingests sensor data and actuator state into the knowledge base | MQTT (subscribe), HTTP (POST/PUT) |
| `analyzer/` | Detects alarms, symptoms and trends | MQTT (subscribe/publish), HTTP (GET) |
| `planner/` | Builds actuator plans with hysteresis and priority | MQTT (subscribe/publish), HTTP (GET) |
| `executor/` | Applies plans to actuators via MQTT; safe state if readings stop | MQTT (subscribe/publish), HTTP (GET) |
| `knowledge/` | FastAPI service holding memory and state | HTTP (REST) |

## Project structure

    autonomous-greenhouse/
    ├── analyzer/              # MAPE-K Analyzer
    ├── common/                # Shared package: settings, message models, MQTT and Knowledge clients, logging
    ├── docs/                  # Design document (Typst source + PDF)
    ├── executor/              # MAPE-K Executor
    ├── knowledge/             # FastAPI knowledge base
    ├── managed-resources/     # Greenhouse simulator
    ├── monitor/               # MAPE-K Monitor
    ├── planner/               # MAPE-K Planner
    ├── compose.ghcr.yml       # Overlay: use the published images instead of building
    ├── docker-compose.yml     # Orchestrates the full pipeline
    ├── Makefile               # Common tasks (make help)
    ├── greenhouse.conf        # Shared configuration
    ├── mosquitto.acl          # What each broker user can publish and read
    ├── mosquitto.conf         # Mosquitto configuration
    ├── pyproject.toml         # uv workspace (one pyproject.toml per service)
    ├── thresholds.json        # Metric thresholds (ideal / secure / alarm)
    └── uv.lock                # Pinned versions of every dependency

## Design decisions

- **MAPE-K over a single PID loop** — the system requires a clean
  separation between reasoning (analyzer, planner) and actuation
  (executor), so each layer can evolve independently.
- **MQTT for control, HTTP for data** — MQTT is a natural fit for
  asynchronous, decoupled events; HTTP is simpler for synchronous reads
  and writes of shared state.
- **Hysteresis in the planner** — the thresholds for turning an
  actuator on and off are different, to avoid thrashing when a metric
  sits near a boundary.
- **Priority hierarchy** — when two metrics want the same actuator in
  opposite directions, the one with higher priority wins. Temperature
  and pH come first (they can kill the plant in minutes), then soil
  moisture and relative humidity, then CO₂ and conductivity.
- **Bounded short-term memory** — the analyzer's window is capped at 20
  readings (one simulated 20-minute window), keeping memory and query
  cost bounded regardless of runtime.

## Future work

- [ ] Long-term memory aggregation (9 logs ≈ 3 h) and pattern detection
- [ ] Unit tests for `check_sensors`, `check_trends` and `build_plan`
- [ ] Prometheus + Grafana dashboards
- [ ] Replace the simulator with real sensor hardware

## License

MIT — see [LICENSE](LICENSE).
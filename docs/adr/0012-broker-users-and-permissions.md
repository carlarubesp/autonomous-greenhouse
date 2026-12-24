# 0012. One broker user per service, with its own permissions

- Status: Accepted
- Date: 2026-12-24
- Deciders: Carla Rubio Espiñeira

## Context and problem statement

The broker accepted anonymous connections, on ports published to the host.
Anyone who could reach it could read everything, publish false readings and
command the actuators. The failsafes of the executor (ADR-0010, ADR-0011)
trust what arrives on those topics.

## Decision drivers

- Only the executor (and a person, on purpose) commands the actuators.
- No passwords in the repository, and none that everybody knows.
- Starting the system must stay easy.

## Considered options

1. One user per service, with an ACL.
2. One shared user for every service.
3. TLS client certificates.

## Decision outcome

Chosen option: **1**.

- **Users:** `monitor`, `analyzer`, `planner`, `executor` and `simulator`
  can only publish and receive the topics they use (`mosquitto.acl`).
  `operator`, for a person, can use every `greenhouse/` topic: it is the only
  one that can send `greenhouse/reset`. `healthcheck` only reads the broker's
  uptime.
- **Passwords:** in `.env`, which is not in the repository. There are no
  defaults: Docker Compose does not start without them. `make env` creates
  `.env` with random ones and never changes an existing file.
- **In the broker:** `scripts/start-broker.sh` hashes the passwords into a
  file in memory each time it starts, so changing one only needs `.env` and
  `docker compose up -d`. Only letters, digits, `_` and `-` are valid:
  Mosquitto would cut a password at a `:` without a warning.
- **Websockets:** the listener on port 8001 is removed, because nothing uses
  it. The frontend will add it back with its own read-only user (ADR-0007).

### Consequences

- Good: a faulty or compromised service cannot command the actuators, unless
  it is the executor.
- Bad: Mosquitto does not report what the ACL denies. The client gets a
  normal answer and nothing is logged, so a missing permission looks like a
  silent service. `tests/test_broker_security.py` compares the ACL with the
  topics each service really uses, and CI starts the broker and checks that
  it applies the ACL (`scripts/check-broker.sh`).
- Bad: a new topic needs a line in `mosquitto.acl` as well, and
  `docker compose restart mosquitto`: the broker reads it when it starts.
- Bad: every Compose command needs `.env`, even `build`.
- Not covered: traffic is not encrypted, so passwords can be read by someone
  listening on the network, and the Knowledge API (port 5000) still has no
  authentication.

## Pros and cons of the options

### Option 2: one shared user

- Good: one password.
- Bad: any service can command the actuators.

### Option 3: client certificates

- Good: also encrypts the traffic.
- Bad: a certificate authority to run and certificates to renew, too much for
  a system on one machine.

## Links

- ADR-0003 (MQTT and REST), ADR-0007 (frontend), ADR-0010 (safe state).

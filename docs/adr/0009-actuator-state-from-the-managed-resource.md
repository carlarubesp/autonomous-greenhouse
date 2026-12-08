# 0009. The managed resource is the source of truth for actuator state

- Status: Accepted
- Date: 2026-12-08
- Deciders: Carla Rubio Espiñeira

## Context and problem statement

Until now the executor wrote to Knowledge the state it had just commanded,
and the planner and executor decided on that state. Knowledge therefore held
what was asked for, not what the actuators did: a lost or late command, or a
restarted simulator (which starts with everything off), left Knowledge
believing an actuator was on when it was off, or the other way round, and the
executor then skipped the command that would have fixed it.

The planner and executor also need to know that the state they decide on
belongs to the tick they are deciding for (ADR-0004), not to an older one.

## Decision drivers

- Plant safety: decide on what the actuators really do.
- One writer per piece of state.
- Keep the split of ADR-0003: MQTT for events, Knowledge over REST for state.
- Work the same with the hardware gateway (ADR-0008).

## Considered options

1. The executor keeps writing the commanded state (status quo).
2. The managed resource reports its real state over MQTT; the monitor stores
   it in Knowledge.
3. The managed resource reports its real state; Knowledge subscribes to it.
4. The actuator state travels inside each reading.

## Decision outcome

Chosen option: **2**, because the monitor already brings what the managed
resource observes into Knowledge, and Knowledge stays a REST service.

- Every tick the simulator (or gateway) publishes an `ActuatorReport` on
  `greenhouse/actuators/state`: the eight actuators, stamped with the
  `run_id` and `seq` of that tick's reading and a `ts`. It is published
  **retained** and **before** the reading of the same tick.
- The monitor stores it with `PUT /actuators`, which replaces the whole
  state. `GET /actuators` answers 404 until the first report.
- The executor no longer writes to Knowledge.
- The planner and executor act only on a report of the same `run_id` and of
  their tick or a later one; otherwise they skip the tick with a warning.

### Consequences

- Good: Knowledge shows what the actuators really did; a lost command is
  sent again on the next tick instead of being forgotten.
- Good: after a simulator restart nothing is decided on the old run's state.
- Good: a monitor that reconnects gets the latest state at once (retained).
- Bad: a command is reflected in Knowledge one tick later, so if the loop is
  slower than a tick the executor may send the same command twice. Commands
  are idempotent (`HEATER_ON` twice leaves it on), so this is harmless.
- Bad: if the state of the tick is not in Knowledge in time, that tick is
  skipped. Publishing the state before the reading makes this rare.
- Bad: one more message per tick and one more topic.

## Pros and cons of the options

### Option 1: commanded state

- Good: no new message.
- Bad: Knowledge can disagree with reality and nothing corrects it.

### Option 3: Knowledge subscribes

- Good: one hop fewer.
- Bad: Knowledge becomes an MQTT client too, against ADR-0003.

### Option 4: state inside the reading

- Good: correlation for free, one message per tick.
- Bad: mixes sensors and actuators in one contract; a gateway may report
  them at different rates.

## Links

- ADR-0003 (MQTT for control, REST for state), ADR-0004 (time base),
  ADR-0008 (hardware gateway).

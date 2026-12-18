# 0011. Heater failsafe in the executor

- Status: Accepted
- Date: 2026-12-18
- Deciders: Carla Rubio Espiñeira

## Context and problem statement

The heater is the actuator that can do the most harm by staying on: it can
cook the plants or, on real hardware, start a fire. Two gaps were left:

- With readings, only the planner switches the heater off. A planner bug or
  a command that does not take effect could leave it on while it is far too
  hot.
- Without readings, the safe state (ADR-0010) leaves the heater as it is at
  night, so it may stay on with nobody measuring the temperature. Switching
  it off for good is no answer either: in a cold night the plants freeze
  (in the simulator, a night without heating tends to 8 °C, below the
  10 °C alarm minimum).

## Decision drivers

- The heater must never stay on without a limit, whatever else fails.
- Do not freeze the plants to avoid overheating them.
- Need only the broker, like the safe state.

## Considered options

1. Leave it to the planner (status quo).
2. A failsafe in the executor: alarm maximum with readings, on/off cycles
   without them.
3. Switch the heater off for good when readings stop.

## Decision outcome

Chosen option: **2**, because the executor already watches the readings and
sends the commands (ADR-0010).

- **With readings:** when a new reading is above the alarm maximum of its
  day or night profile (32 °C by day, 22 °C at night), the executor logs an
  ERROR and switches the heater off. Until a reading is back at or below the
  maximum, plans cannot switch it on, and a heater that shows as on is
  switched off again.
- **Without readings:** a heater that was on goes through cycles of
  **10 min on and 20 min off**, counted from the moment the safe state
  starts, for as long as the silence lasts. If its state is not known (no
  report yet, or a heater command sent and not yet seen in a report) it is
  switched off after 10 min and left off. It is never switched on unless it
  was known to be on, nor if the last reading was above the maximum.
- The durations can be changed with `HEATER_MAX_ON_SECONDS` and
  `HEATER_REST_SECONDS`, to try the cycle without waiting half an hour.
  Anything but a positive, finite number stops the executor at start.
- A reading with a NaN or infinite value is invalid, so it counts as no
  reading. Otherwise a broken sensor would clear the alarm, since NaN is
  never above any limit.
- The first new reading ends the cycle and the planner decides again.

### Consequences

- Good: the heater has a limit in every case where the executor and the
  broker are up.
- Good: a cold night without sensors still gets a third of the heat.
- Bad: the cycle is blind: it may heat when it is not needed, or not enough.
- Bad: one more rule outside the planner, like ADR-0010.
- Bad: if the executor or the broker is down, nothing limits the heater. The
  hardware gateway needs its own maximum on-time (ADR-0008).

## Pros and cons of the options

### Option 1: the planner only

- Good: one place decides.
- Bad: no limit if the planner, the analyzer or Knowledge fails.

### Option 3: off for good without readings

- Good: simplest, and no risk of overheating.
- Bad: the plants freeze on a cold night.

## Links

- ADR-0008 (hardware gateway), ADR-0010 (safe state when readings stop).

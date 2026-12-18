# 0010. The executor switches to a safe state when readings stop

- Status: Accepted
- Date: 2026-12-13
- Deciders: Carla Rubio Espiñeira

## Context and problem statement

Plans are made from readings. When readings stop (a dead sensor gateway, a
lost link, a stopped simulator) no plan is made and every actuator stays as
it was. A dosing pump or the water pump that was on stays on for as long as
the silence lasts.

Something must notice the silence and act, and it must work when other parts
of the loop have failed too.

## Decision drivers

- Plant safety, with as few working parts as possible.
- One service sends actuator commands, not two.
- Reuse the confirmation and retries of commands.

## Considered options

1. The executor listens to the readings and acts by itself.
2. The monitor notices the silence and tells the executor.
3. A separate watchdog service.

## Decision outcome

Chosen option: **1**, because the executor is the last step before the
actuators: it needs only the broker, not the monitor, the analyzer, the
planner or Knowledge.

- The executor subscribes to `greenhouse/sensors/status`. After **30 real
  seconds** (60 ticks of the simulator) without a new valid reading it logs
  an ERROR and sends the safe state. A repeated or invalid reading does not
  count as new. The count also starts when the executor starts.
- **Safe state:** every actuator off, except the heater, which keeps its
  state at night so the plants do not freeze. Day or night is the one of the
  last reading; if there was none, the heater is left as it is.
- The OFF commands are sent whatever the last reported state, which may be
  old. While the sensors are down, plans are ignored, and an actuator that a
  report shows as on is switched off again, for as long as it shows as on
  (an error is logged after every two retries).
- The first new valid reading ends the safe state, and the next plan is
  applied.

| Actuator | Day | Night, or unknown |
|---|---|---|
| Heater | Off | Keeps its state |
| Fan, sprinklers, CO2 injector, water pump | Off | Off |
| Acid, base and nutrient dosing | Off | Off |

### Consequences

- Good: it works with the rest of the loop down.
- Good: no new message or topic.
- Bad: the executor decides something by itself, which in MAPE-K is the
  planner's job. It is limited to this fixed table.
- Bad: at night the heater may stay on with nobody measuring the
  temperature. A maximum on-time without readings will limit it.
- Bad: day or night is not updated during the silence, so a silence that
  starts by day keeps the heater off into the night.
- Bad: if the executor or the broker is down, the commands do not arrive.
  The hardware gateway must have its own safe state (ADR-0008). Commands
  sent while the broker is down wait in the executor and go out, before any
  new one, when it reconnects.

## Pros and cons of the options

### Option 2: the monitor notices

- Good: observing is the monitor's job.
- Bad: needs a new message, and there is no watchdog if the monitor fails.

### Option 3: a separate service

- Good: independent of the loop.
- Bad: one more container, and two services sending commands.

## Links

- ADR-0002 (MAPE-K), ADR-0004 (time base), ADR-0008 (hardware gateway),
  ADR-0009 (actuator state).

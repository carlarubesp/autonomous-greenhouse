"""Follow each command until the reported actuator state confirms it."""

from dataclasses import dataclass
from typing import Any

# A command should show in the state of the next tick. If it has not after
# this many ticks, it is sent again, at most MAX_RETRIES times.
CONFIRM_TICKS = 2
MAX_RETRIES = 2


@dataclass
class Pending:
    desired: bool
    sent_at: int  # seq of the tick the command was last sent in
    retries: int = 0


@dataclass
class Outcome:
    confirmed: list[tuple[str, bool]]
    resend: list[tuple[str, bool, int]]  # actuator, desired, attempt
    failed: list[tuple[str, bool]]


class CommandTracker:
    """Commands sent and not yet seen in the reported actuator state."""

    def __init__(self) -> None:
        self.run_id: str | None = None
        self.pending: dict[str, Pending] = {}

    def needs_command(self, actuator: str, desired: bool, current: bool) -> bool:
        """Whether a plan wanting ``desired`` must send a command now."""
        if current == desired:
            # Already there (or the plan changed its mind): nothing to chase.
            self.pending.pop(actuator, None)
            return False
        waiting = self.pending.get(actuator)
        return waiting is None or waiting.desired != desired

    def sent(self, actuator: str, desired: bool, run_id: str, seq: int) -> None:
        if run_id != self.run_id:
            self.pending.clear()
            self.run_id = run_id
        self.pending[actuator] = Pending(desired, seq)

    def cancel(self) -> None:
        """Stop chasing every pending command."""
        self.pending.clear()

    def check(self, report: dict[str, Any]) -> Outcome:
        """Compare the pending commands with the state of a tick."""
        outcome = Outcome([], [], [])
        if report["run_id"] != self.run_id:
            # The simulator restarted: the planner decides again for the new
            # run, so the old commands are not chased.
            self.pending.clear()
            return outcome

        actuators = report["actuators"]
        for actuator, waiting in list(self.pending.items()):
            if actuators[actuator] == waiting.desired:
                del self.pending[actuator]
                outcome.confirmed.append((actuator, waiting.desired))
            elif report["seq"] >= waiting.sent_at + CONFIRM_TICKS:
                if waiting.retries < MAX_RETRIES:
                    waiting.retries += 1
                    waiting.sent_at = report["seq"]
                    outcome.resend.append((actuator, waiting.desired, waiting.retries))
                else:
                    del self.pending[actuator]
                    outcome.failed.append((actuator, waiting.desired))
        return outcome

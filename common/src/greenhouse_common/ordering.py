"""Act only on messages in order (ADR-0004) and on current state (ADR-0009)."""

from collections.abc import Mapping
from typing import Any


class SequenceGuard:
    """Accepts a message only if it is newer than the last one accepted.

    Messages are compared by ``seq`` within the same ``run_id``. A message
    from a new run is accepted whatever its ``seq`` (the data source
    restarted and counts from 0 again); the previous runs are then retired,
    so a late message from one of them is discarded.
    """

    def __init__(self) -> None:
        self._run_id: str | None = None
        self._seq = -1
        self._retired: set[str] = set()

    def accept(self, run_id: str, seq: int) -> bool:
        """Whether a message with this ``run_id`` and ``seq`` is newer."""
        if run_id in self._retired:
            return False
        if run_id != self._run_id:
            if self._run_id is not None:
                self._retired.add(self._run_id)
            self._run_id = run_id
        elif seq <= self._seq:
            return False
        self._seq = seq
        return True


def is_current(report: Mapping[str, Any] | None, run_id: str, seq: int) -> bool:
    """Whether an actuator report can be used to act on tick ``seq``.

    It must be of the same run and of that tick or a later one (ADR-0009):
    deciding on an older state could undo or repeat what was already done.
    """
    return report is not None and report["run_id"] == run_id and report["seq"] >= seq

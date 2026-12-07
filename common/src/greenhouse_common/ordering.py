"""Discard messages that arrive out of order (ADR-0004)."""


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

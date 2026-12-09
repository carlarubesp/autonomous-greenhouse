"""Consumers act only on messages newer than the last one they accepted."""

from greenhouse_common.ordering import SequenceGuard, is_current


def test_the_first_message_is_accepted() -> None:
    assert SequenceGuard().accept("run-1", 7)


def test_newer_messages_are_accepted_even_with_gaps() -> None:
    guard = SequenceGuard()

    assert [guard.accept("run-1", seq) for seq in (0, 1, 5)] == [True] * 3


def test_a_repeated_or_older_message_is_discarded() -> None:
    guard = SequenceGuard()
    guard.accept("run-1", 5)

    assert not guard.accept("run-1", 5)
    assert not guard.accept("run-1", 4)
    assert guard.accept("run-1", 6)


def test_a_new_run_starts_over() -> None:
    # The data source restarted: its seq is back at 0 with a new run_id.
    guard = SequenceGuard()
    guard.accept("run-1", 500)

    assert guard.accept("run-2", 0)
    assert not guard.accept("run-2", 0)
    assert guard.accept("run-2", 1)


def test_a_late_message_from_a_previous_run_is_discarded() -> None:
    guard = SequenceGuard()
    guard.accept("run-1", 500)
    guard.accept("run-2", 0)

    assert not guard.accept("run-1", 501)
    assert guard.accept("run-2", 1)


STATE = {"run_id": "run-1", "seq": 5}


def test_a_state_of_the_same_tick_or_later_is_current() -> None:
    assert is_current(STATE, "run-1", 5)
    assert is_current(STATE, "run-1", 4)


def test_an_older_state_is_not_current() -> None:
    assert not is_current(STATE, "run-1", 6)


def test_a_state_of_another_run_is_not_current() -> None:
    assert not is_current(STATE, "run-2", 0)


def test_no_state_is_not_current() -> None:
    assert not is_current(None, "run-1", 0)

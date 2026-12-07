import itertools

import pytest

from mcsm.core.state import (
    ALLOWED_ACTIONS,
    Action,
    ActionNotAllowed,
    InvalidTransition,
    State,
    can_do,
    can_transition,
    check_action,
    check_transition,
)

OK = {
    (State.STOPPED, State.STARTING),
    (State.STARTING, State.RUNNING),
    (State.STARTING, State.CRASHED),
    (State.STARTING, State.STOPPED),
    (State.RUNNING, State.STOPPING),
    (State.RUNNING, State.CRASHED),
    (State.RUNNING, State.STOPPED),
    (State.STOPPING, State.STOPPED),
    (State.CRASHED, State.STARTING),
    (State.ORPHAN, State.STOPPED),
}


@pytest.mark.parametrize("a,b", list(itertools.product(State, State)))
def test_transition_table_is_exact(a, b):
    assert can_transition(a, b) == ((a, b) in OK)
    if (a, b) in OK:
        check_transition(a, b)
    else:
        with pytest.raises(InvalidTransition):
            check_transition(a, b)


def test_stopping_allows_no_actions_including_kill():
    assert ALLOWED_ACTIONS[State.STOPPING] == frozenset()
    for act in Action:
        assert not can_do(State.STOPPING, act)
        with pytest.raises(ActionNotAllowed):
            check_action(State.STOPPING, act)


def test_orphan_only_kill():
    assert ALLOWED_ACTIONS[State.ORPHAN] == frozenset({Action.KILL})


def test_command_only_when_running():
    for s in State:
        assert can_do(s, Action.SEND_COMMAND) == (s is State.RUNNING)


def test_kill_matrix():
    expect = {State.STARTING, State.RUNNING, State.ORPHAN}
    for s in State:
        assert can_do(s, Action.KILL) == (s in expect)


def test_start_matrix():
    for s in State:
        assert can_do(s, Action.START) == (s in {State.STOPPED, State.CRASHED})


def test_labels_japanese():
    assert State.ORPHAN.label == "管理外で稼働中"

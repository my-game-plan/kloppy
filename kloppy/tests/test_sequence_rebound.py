"""A shot ends a sequence only when it is a goal: a rebound stays in the attack."""
from datetime import timedelta
from types import SimpleNamespace

import pytest

from kloppy.domain import (
    BallOutEvent,
    EventDataset,
    GoalkeeperActionType,
    GoalkeeperEvent,
    GoalkeeperQualifier,
    Ground,
    PassEvent,
    PassResult,
    Period,
    Point,
    SetPieceQualifier,
    SetPieceType,
    ShotEvent,
    ShotResult,
    Team,
)
from kloppy.domain.services.event_factory import create_event
from kloppy.domain.services.state_builder.builders.sequence import (
    SequenceStateBuilder,
)

HOME = Team(team_id="home", name="Home", ground=Ground.HOME)
AWAY = Team(team_id="away", name="Away", ground=Ground.AWAY)
PERIOD = Period(
    id=1, start_timestamp=timedelta(0), end_timestamp=timedelta(minutes=45)
)
SECOND_HALF = Period(
    id=2,
    start_timestamp=timedelta(minutes=45),
    end_timestamp=timedelta(minutes=90),
)


def _event(cls, team, result=None, qualifiers=None):
    return dict(cls=cls, team=team, result=result, qualifiers=qualifiers or [])


def home_pass(*qualifiers):
    return _event(PassEvent, HOME, PassResult.COMPLETE, list(qualifiers))


def away_pass(*qualifiers):
    return _event(PassEvent, AWAY, PassResult.COMPLETE, list(qualifiers))


def shot(result, team=HOME):
    return _event(ShotEvent, team, result)


def keeper(action):
    return _event(
        GoalkeeperEvent, AWAY, None, [GoalkeeperQualifier(value=action)]
    )


def _sequence_ids(*specs):
    """The sequence id of every event, numbered in order."""
    events = []
    for i, spec in enumerate(specs):
        kwargs = dict(
            event_id=str(i),
            period=spec.get("period", PERIOD),
            timestamp=timedelta(seconds=i),
            team=spec["team"],
            player=None,
            coordinates=Point(0.9, 0.5),
            raw_event={},
            result=spec["result"],
            qualifiers=spec["qualifiers"],
            ball_owning_team=None,
            ball_state=None,
        )
        if spec["cls"] is PassEvent:
            kwargs.update(
                receive_timestamp=timedelta(seconds=i),
                receiver_player=None,
                receiver_coordinates=None,
            )
        events.append(create_event(spec["cls"], **kwargs))
    dataset = EventDataset(
        metadata=SimpleNamespace(periods=[PERIOD], teams=[HOME, AWAY]),
        records=events,
    )
    builder = SequenceStateBuilder()
    state = builder.initial_state(dataset)
    for event in dataset.events:
        state = builder.reduce_before(state, event)
        event.state["sequence"] = state
        state = builder.reduce_after(state, event)
    builder.post_process(dataset.events)
    return [event.state["sequence"].sequence_id for event in dataset.events]


@pytest.mark.parametrize(
    "result", [ShotResult.SAVED, ShotResult.BLOCKED, ShotResult.POST]
)
def test_rebound_stays_in_the_sequence(result):
    ids = _sequence_ids(
        home_pass(),
        shot(result),
        keeper(GoalkeeperActionType.SAVE),
        shot(ShotResult.SAVED),
        home_pass(),
    )
    assert ids == [1, 1, 1, 1, 1]


@pytest.mark.parametrize("result", [ShotResult.GOAL, ShotResult.OWN_GOAL])
def test_a_goal_ends_the_sequence(result):
    ids = _sequence_ids(home_pass(), shot(result), home_pass())
    assert ids == [1, 1, 2]


def test_the_ball_going_out_ends_the_sequence():
    ids = _sequence_ids(
        home_pass(),
        shot(ShotResult.OFF_TARGET),
        _event(BallOutEvent, HOME),
        home_pass(),
    )
    assert ids == [1, 1, 1, 2]


def test_a_corner_after_a_shot_is_a_new_sequence_without_a_ball_out_event():
    ids = _sequence_ids(
        home_pass(),
        shot(ShotResult.SAVED),
        home_pass(SetPieceQualifier(value=SetPieceType.CORNER_KICK)),
    )
    assert ids == [1, 1, 2]


def test_the_opponent_taking_the_ball_ends_the_sequence():
    assert _sequence_ids(
        home_pass(),
        shot(ShotResult.SAVED),
        keeper(GoalkeeperActionType.PICK_UP),
    ) == [1, 1, 2]
    assert _sequence_ids(
        home_pass(),
        shot(ShotResult.BLOCKED),
        away_pass(),
        shot(ShotResult.SAVED),
    ) == [1, 1, 2, 3]


def test_half_time_ends_the_sequence():
    """Also when the kick-off is not tagged as a set piece"""
    first, second, third = _sequence_ids(
        home_pass(),
        shot(ShotResult.SAVED),
        dict(home_pass(), period=SECOND_HALF),
    )
    assert first == second
    assert third != second

from datetime import timedelta
from typing import Optional

from kloppy.domain import (
    EventDataset,
    EventFactory,
    PassResult,
    PassEvent,
    CarryEvent,
    RecoveryEvent,
    ClearanceEvent,
    TakeOnEvent,
    ShotEvent,
    InterceptionEvent,
    BallReceiptResult,
    MiscontrolEvent,
    FoulCommittedEvent,
    Unit,
)
from kloppy.domain.services.synthetic_event_generators.synthetic_event_generator import (
    PASS_VELOCITY_ESTIMATE_MS,
    SyntheticEventGenerator,
)

POSSESSING_ON_BALL = (
    PassEvent,
    ShotEvent,
    TakeOnEvent,
    CarryEvent,
    RecoveryEvent,
    ClearanceEvent,
    InterceptionEvent,
    RecoveryEvent,
)


class SyntheticBallReceiptGenerator(SyntheticEventGenerator):
    def __init__(self, event_factory: Optional[EventFactory] = None, **kwargs):
        self.event_factory = event_factory or EventFactory()
        self.pass_velocity_estimate_ms = (
            kwargs.get("pass_velocity_estimate_ms")
            or PASS_VELOCITY_ESTIMATE_MS
        )

    def add_synthetic_event(self, dataset: EventDataset) -> EventDataset:

        for idx, event in enumerate(dataset.events):
            if (
                isinstance(event, PassEvent)
                and event.result == PassResult.COMPLETE
            ):
                idx_plus = 1
                result = None
                while idx + idx_plus < len(dataset.events):
                    next_event = dataset.events[idx + idx_plus]

                    if isinstance(next_event, POSSESSING_ON_BALL):
                        result = (
                            BallReceiptResult.COMPLETE
                            if event.team.team_id == next_event.team.team_id
                            else BallReceiptResult.INCOMPLETE
                        )
                        break
                    elif isinstance(next_event, MiscontrolEvent):
                        result = BallReceiptResult.INCOMPLETE
                        break
                    elif isinstance(next_event, FoulCommittedEvent):
                        result = (
                            BallReceiptResult.INCOMPLETE
                            if event.team.team_id == next_event.team.team_id
                            else BallReceiptResult.COMPLETE
                        )
                        break

                    idx_plus += 1

                # A receipt is a location as much as an outcome: it is placed
                # at the pass's arrival point. A pass the provider shipped
                # without one (Opta, sporadically: Roda JC - NAC Breda 2639224)
                # would either crash the flight-time estimate below on
                # `None.x` or emit a receipt with no coordinates, which the
                # consumers downstream (zones, SPADL) cannot place. Skip it.
                if (
                    result is not None
                    and event.receiver_coordinates is not None
                ):
                    if event.receive_timestamp:
                        receive_timestamp = event.receive_timestamp
                    else:
                        receive_timestamp = event.timestamp + timedelta(
                            seconds=dataset.metadata.pitch_dimensions.distance_between(
                                event.coordinates,
                                event.receiver_coordinates,
                                Unit.METERS,
                            )
                            / self.pass_velocity_estimate_ms
                        )
                    # The ball cannot arrive after the action that decided the
                    # receipt, whether we estimated the arrival or the provider
                    # stated it. StatsBomb states it as the pass timestamp plus
                    # a float duration, which lands up to a millisecond past
                    # the next event on most passes (765 of a match: Watford -
                    # Blackburn 4072077). Out of order by even that much, the
                    # receipt breaks every consumer that walks the events in
                    # time, and minutes played went negative for a substitute.
                    if next_event.period == event.period:
                        receive_timestamp = min(
                            receive_timestamp, next_event.timestamp
                        )

                    generic_event_args = {
                        "event_id": f"ball_receipt-{event.event_id}",
                        "coordinates": event.receiver_coordinates,
                        "team": event.team,
                        "player": event.receiver_player,
                        "ball_owning_team": event.ball_owning_team,
                        "ball_state": event.ball_state,
                        "period": event.period,
                        "timestamp": receive_timestamp,
                        "raw_event": None,
                    }
                    ball_receipt_event_args = {
                        "qualifiers": None,
                        "result": result,
                    }
                    new_ball_receipt = self.event_factory.build_ball_receipt(
                        **ball_receipt_event_args,
                        **generic_event_args,
                    )
                    # The receipt is capped at the next on-ball event, but the
                    # events in between (duels, fouls the loop above walks past)
                    # can lie before it in time. Directly after the pass it
                    # would precede them and break chronological order, which
                    # every state builder downstream walks (a phase of play
                    # opened twice: SmrtStats 767117, FC Rupel Boom - KFC
                    # Nijlen). Place it after the last of them it does not
                    # precede.
                    anchor = event
                    for between in dataset.events[
                        idx + 1 : min(idx + idx_plus, len(dataset.events))
                    ]:
                        if (
                            between.period == event.period
                            and between.timestamp <= receive_timestamp
                        ):
                            anchor = between
                    dataset.insert(
                        new_ball_receipt, after_event_id=anchor.event_id
                    )

        return dataset

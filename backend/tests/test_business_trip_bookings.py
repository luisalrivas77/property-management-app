"""Phase 10 §7.46 (2), review of PR #1043: a trip on the current rows of the lines it names
(services/business_trips.current_trip, pure; the read is tested in
tests/api/test_business_trips_api.py)."""

from decimal import Decimal
from uuid import uuid4

from hausbuch.schemas.employment import BusinessTripFact, TripCost
from hausbuch.services.business_trips import current_trip, named_now

OLD, NEW, OTHER, BACK, BACK2 = (uuid4() for _ in range(5))


def _trip(amount: str, *paybacks) -> BusinessTripFact:
    cost = TripCost(kind="fare", amount=Decimal(amount), allocation_id=OLD)
    return BusinessTripFact(
        label="Reise",
        reimbursement="partial" if paybacks else "none",
        reimbursed=Decimal("10.00") if paybacks else Decimal("0"),
        costs=[cost],
        reimbursement_allocation_ids=list(paybacks),
    )


def _costs(fact: BusinessTripFact) -> list[tuple]:
    return [(c.allocation_id, c.amount) for c in fact.costs]


def test_a_current_line_keeps_the_cost_as_saved():
    fact = _trip("100.00")
    got, gone = current_trip(fact, {OLD: [(OLD, Decimal("-300.00"))]})
    assert got == fact and gone == set()


def test_a_split_line_moves_the_cost_capped_at_the_dienstreisen_part():
    got, gone = current_trip(_trip("300.00"), {OLD: [(NEW, Decimal("-250.00"))]})
    assert _costs(got) == [(NEW, Decimal("250.00"))] and gone == set()


def test_a_cost_below_the_line_is_not_raised_by_a_change():
    got, _ = current_trip(_trip("100.00"), {OLD: [(NEW, Decimal("-300.00"))]})
    assert _costs(got) == [(NEW, Decimal("100.00"))]


def test_two_dienstreisen_parts_share_the_cost():
    now = {OLD: [(NEW, Decimal("-150.00")), (OTHER, Decimal("-150.00"))]}
    got, _ = current_trip(_trip("300.00"), now)
    assert _costs(got) == [(NEW, Decimal("150.00")), (OTHER, Decimal("150.00"))]
    assert named_now(_trip("300.00"), now) == {OLD, NEW, OTHER}


def test_a_line_booked_away_is_gone_and_named_still():
    fact = _trip("300.00")
    got, gone = current_trip(fact, {OLD: []})
    assert got == fact and gone == {OLD}


def test_a_payback_moves_to_its_credit_or_is_gone():
    now = {OLD: [(OLD, Decimal("-300.00"))], BACK: [(NEW, Decimal("40.00"))], BACK2: []}
    got, gone = current_trip(_trip("300.00", BACK, BACK2), now)
    assert got.reimbursement_allocation_ids == [NEW, BACK2] and gone == {BACK2}

"""Phase 4b §16 (D399–D402): the trip rule, the trips block of the Anlage N draft and the trips
proposed from the bookings, against business_trips.yaml and business_trip_proposals.yaml."""

from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

import anlage_n_compare as cmp
import pytest
from fixture_models_phase4b import load

from hausbuch.rules.tax import registry
from hausbuch.rules.tax.anlage_n._base import rules_for
from hausbuch.rules.tax.anlage_n.draft import draft_n, itemise
from hausbuch.rules.tax.anlage_n.trips import trip_result, trip_too_long
from hausbuch.rules.tax.business_trips import cost_kind, trip_proposals
from hausbuch.schemas.business_trips import TripLine
from hausbuch.schemas.employment import BusinessTripFact, ReturnInputFact
from hausbuch.schemas.enums import ReturnInputKind

OWNER = UUID("0000000a-0000-4000-8000-000000000002")


def _row(fact: BusinessTripFact, year: int) -> ReturnInputFact:
    return ReturnInputFact(
        id=uuid4(), owner_id=OWNER, kind=ReturnInputKind.BUSINESS_TRIP, tax_year=year, value=fact
    )


_TRIPS = load("business_trips").trips
_REFUSED = load("business_trips").refused
_DRAFTS = load("business_trips").drafts
_PROPOSALS = load("business_trip_proposals").cases


@pytest.mark.rule
@pytest.mark.parametrize("case", _TRIPS, ids=[c.id for c in _TRIPS])
def test_trip(case):
    row, year = _row(case.fact, case.tax_year), case.tax_year
    got = trip_result(row, year, rules_for(year), set(case.gone))
    d, e = got.detail, case.expect
    for name in ("fares", "lodging", "other", "meals", "total", "reimbursed", "deductible"):
        assert getattr(d, name) == getattr(e, name), f"{case.id}: {name}"
    cmp.warnings(got.warnings, e.warnings, case.id)


@pytest.mark.rule
@pytest.mark.parametrize("case", _DRAFTS, ids=[c.id for c in _DRAFTS])
def test_draft_with_trips(case):
    e = case.expect
    rs, tariff = rules_for(case.tax_year), registry.tariff(case.tax_year)
    got = draft_n(case.facts, case.tax_year, rs, tariff)
    for name in ("gross", "wk_itemised", "wk_allowance", "wk_applied", "result"):
        want = getattr(e, name)
        if want is not None:
            assert getattr(got, name) == want, f"{case.id}: {name}"
    components = vars(itemise(case.facts, case.tax_year, rs, tariff).components)
    assert components == e.components.model_dump(), case.id
    lines = {x.key: x.amount for x in got.lines}
    assert lines == {x.key: x.amount for x in e.lines}, case.id
    cmp.warnings(got.warnings, e.warnings, case.id)
    trips = got.components.trips
    assert trips is not None and trips.amount == e.components.trips
    assert len(trips.trips) == sum(1 for r in case.facts.inputs if r.kind == "business_trip")
    # every trips.* line opens its trip rows; none has a Kennzahl yet (Q-O242)
    for line in got.lines:
        if line.key.startswith("trips."):
            assert line.sources and line.kennzahl is None and line.zeile is None


@pytest.mark.rule
@pytest.mark.parametrize("case", _PROPOSALS, ids=[c.id for c in _PROPOSALS])
def test_proposals(case):
    taken = {i for t in case.trips for i in (*t.cost_ids, *t.reimbursement_ids)}
    got = trip_proposals(case.lines, taken)
    want = case.expect
    assert got.unpaired_credits == want.unpaired_credits, case.id
    assert len(got.proposals) == len(want.proposals), case.id
    for p, w in zip(got.proposals, want.proposals, strict=True):
        assert p.owner_id == w.owner_id and p.tax_year == w.tax_year, case.id
        assert [
            (c.allocation_id, c.kind, c.amount, c.paid_on) for c in p.costs
        ] == [
            (UUID(str(c["allocation_id"])), c["kind"], Decimal(str(c["amount"])),
             date.fromisoformat(str(c["paid_on"])))
            for c in w.costs
        ], case.id  # fmt: skip
        assert (p.reimbursement, p.reimbursed) == (w.reimbursement, w.reimbursed), case.id
        assert p.reimbursement_allocation_ids == w.reimbursement_allocation_ids, case.id
        assert (p.first_day, p.last_day) == (w.first_day, w.last_day), case.id
        assert p.needs == w.needs, case.id


@pytest.mark.rule
@pytest.mark.parametrize(
    ("payee", "purpose", "kind"),
    [
        ("Kiosk am Bahnhof", None, "other"),  # „Bahnhof“ is no fare word
        ("Deutsche Bahn", "Ticket", "fare"),
        ("HOTELS.COM", None, "hotel"),
        ("FlixBus", None, "fare"),
        (None, "Übernachtung 2 Nächte", "hotel"),
        ("Muster Pension Fund", None, "other"),
    ],
)
def test_cost_kind_words(payee, purpose, kind):
    line = TripLine(
        allocation_id=uuid4(), booking_date=date(2026, 3, 1), amount=Decimal("-1.00"),
        payee=payee, purpose=purpose,
    )  # fmt: skip
    assert cost_kind(line) == kind


@pytest.mark.rule
@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ({"last_day": None}, "typed together"),
        ({"last_day": date(2026, 3, 8)}, "on or after"),
        ({"last_day": date(2026, 6, 30)}, "three months"),
        ({"breakfasts": 4}, "one breakfast per night"),
        ({"reimbursement": "partial"}, "names the amount"),
        ({"reimbursed": Decimal("1.00")}, "only a partial"),
        ({"away_over_8h": True}, "one-day trip only"),
    ],
)
def test_fact_refuses(change, problem):
    base = {
        "label": "Dienstreise",
        "reimbursement": "none",
        "first_day": date(2026, 3, 9),
        "last_day": date(2026, 3, 12),
    }
    with pytest.raises(ValueError, match=problem):
        BusinessTripFact.model_validate(base | change)


@pytest.mark.rule
def test_a_cost_on_a_booking_gone_counts_nothing_and_says_so():
    """Phase 10 §7.46 (2), review of PR #1043: a booking the trip names that is no
    „Dienstreisen“ line any more (`trip_bookings_gone`) leaves its cost out of the trip and of
    Anlage N, with anlage_n.trip_booking_gone; a cost typed without a booking still counts."""
    case = next(
        c
        for c in _DRAFTS
        if any(isinstance(r.value, BusinessTripFact) and r.value.costs for r in c.facts.inputs)
    )
    rs, tariff = rules_for(case.tax_year), registry.tariff(case.tax_year)
    gone = uuid4()
    inputs, trip = [], None
    for r in case.facts.inputs:
        if trip is None and isinstance(r.value, BusinessTripFact) and r.value.costs:
            first = r.value.costs[0].model_copy(update={"allocation_id": gone})
            value = r.value.model_copy(update={"costs": [first, *r.value.costs[1:]]})
            r = trip = r.model_copy(update={"value": value})
        inputs.append(r)
    assert trip is not None
    lost = trip.value.costs[0].amount  # type: ignore[union-attr]
    before = trip_result(trip, case.tax_year, rs)
    after = trip_result(trip, case.tax_year, rs, {gone})
    sums = ("fares", "hotel", "other")
    assert sum(getattr(before.detail, n) for n in sums) - lost == sum(
        getattr(after.detail, n) for n in sums
    )
    assert "anlage_n.trip_booking_gone" in [w.code for w in after.warnings]
    assert "anlage_n.trip_booking_gone" not in [w.code for w in before.warnings]
    facts = case.facts.model_copy(update={"inputs": inputs, "trip_bookings_gone": [gone]})
    assert "anlage_n.trip_booking_gone" in [
        w.code for w in draft_n(facts, case.tax_year, rs, tariff).warnings
    ]


@pytest.mark.rule
def test_one_booking_named_once():
    a = uuid4()
    with pytest.raises(ValueError, match="named once"):
        BusinessTripFact.model_validate(
            {
                "label": "x",
                "reimbursement": "none",
                "costs": [{"kind": "fare", "amount": "1.00", "allocation_id": a}],
                "reimbursement_allocation_ids": [a],
            }
        )


@pytest.mark.rule
@pytest.mark.parametrize("case", _REFUSED, ids=[c.id for c in _REFUSED])
def test_refused(case):
    """§16.9: the schema refuses a trip across 31 Dec and „Nein“ with a paired payback; the rule's
    trip_too_long refuses a trip reaching three calendar months, which the write checks."""
    if case.expect.refused_by == "schema":
        with pytest.raises(ValueError, match=case.expect.message):
            BusinessTripFact.model_validate(case.fact)
        return
    fact = BusinessTripFact.model_validate(case.fact)
    assert trip_too_long(fact, rules_for(case.tax_year)), case.id


@pytest.mark.rule
@pytest.mark.parametrize(
    ("first", "last", "refused"),
    [
        (date(2026, 2, 1), date(2026, 4, 30), False),
        (date(2026, 2, 1), date(2026, 5, 1), True),
        (date(2026, 11, 30), date(2026, 12, 31), False),  # within the year, a month
        (date(2026, 1, 31), date(2026, 4, 29), False),  # 31 Jan + 3 months = 30 Apr
        (date(2026, 1, 31), date(2026, 4, 30), True),
        (date(2026, 9, 1), date(2026, 11, 30), False),
    ],
)
def test_three_calendar_months(first, last, refused):
    fact = BusinessTripFact(
        label="x", reimbursement="none", first_day=first, last_day=last, costs=[]
    )
    assert trip_too_long(fact, rules_for(2026)) is refused
    assert all(
        not trip_too_long(c.fact, rules_for(c.tax_year)) for c in _TRIPS
    )  # every accepted case is inside the bound


@pytest.mark.rule
def test_a_released_payback_is_listed_without_a_trip_again():
    """§16.9 point 3: a trip saved with its cost but without its paired credit (released, or
    „Nein“) leaves the credit unnamed; it is listed under „Erstattungen ohne Reise“."""
    debit, credit = uuid4(), uuid4()
    lines = [
        TripLine(
            allocation_id=debit,
            booking_date=date(2026, 3, 9),
            amount=Decimal("-600.00"),
            payee="Hotel",
            owner_ids=[OWNER],
        ),
        TripLine(
            allocation_id=credit,
            booking_date=date(2026, 4, 2),
            amount=Decimal("600.00"),
            payee="Muster GmbH",
            owner_ids=[OWNER],
        ),
    ]
    paired = trip_proposals(lines, set())
    assert paired.unpaired_credits == [] and len(paired.proposals) == 1
    released = trip_proposals(lines, {debit})
    assert released.proposals == [] and released.unpaired_credits == [credit]

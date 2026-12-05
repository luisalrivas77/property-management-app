"""The Nebenkostenpauschale rise test against flat_rate_rise.yaml and the letter's figures
against flat_rate_letter.yaml (docs/phases/phase-4.md D155): every field compares exactly,
sources included."""

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from fixture_models_phase4 import FlatRateFixture, FlatRateLetterFixture, load

from hausbuch.rules.performance.flat_rate import (
    flat_rate_check,
    flat_rate_letter,
    month_after_next,
)
from hausbuch.schemas.allocation import AllocationCategory, ServicePeriod
from hausbuch.schemas.enums import OperatingCostsTerms
from hausbuch.schemas.performance import (
    FlatRateCheck,
    FlatRateLetterFigures,
    FlatRateVerdict,
    RateBasis,
)

FIXTURE = load("flat_rate_rise")
assert isinstance(FIXTURE, FlatRateFixture)
LETTER = load("flat_rate_letter")
assert isinstance(LETTER, FlatRateLetterFixture)


def _case(case_id: str):
    return next(c for c in FIXTURE.cases if c.id == case_id)


@pytest.mark.rule
@pytest.mark.parametrize("case", FIXTURE.cases, ids=lambda c: c.id)
def test_flat_rate_rise_fixture(case):
    got = flat_rate_check(case.facts, case.today, plans=case.plans)
    want = FlatRateCheck.model_validate(case.expect.model_dump())
    assert got == want, case.id


def test_month_after_next():
    assert month_after_next(date(2027, 1, 15)) == date(2027, 3, 1)
    assert month_after_next(date(2027, 1, 1)) == date(2027, 3, 1)
    assert month_after_next(date(2027, 11, 30)) == date(2028, 1, 1)


def test_no_flat_rate_tenancy_gives_an_empty_check():
    case = _case("fall_lowers")
    tenancies = [
        t.model_copy(update={"operating_costs_terms": OperatingCostsTerms.PREPAYMENT})
        for t in case.facts.tenancies
    ]
    facts = case.facts.model_copy(update={"tenancies": tenancies})
    got = flat_rate_check(facts, case.today, plans=case.plans)
    assert (got.tenancies, got.levels, got.pauschalen_total) == ([], [], Decimal("0.00"))


def test_an_ended_tenancy_is_not_in_force():
    case = _case("hausgeld_rise_three_rooms")
    ended = case.facts.tenancies[2].model_copy(update={"end_date": date(2027, 1, 31)})
    facts = case.facts.model_copy(update={"tenancies": [*case.facts.tenancies[:2], ended]})
    got = flat_rate_check(facts, case.today, plans=case.plans)
    # Zimmer 3 gone: 45.00 split over 100 + 150 = 250 → 18.00 and 27.00
    assert [t.rise for t in got.tenancies] == [Decimal("18.00"), Decimal("27.00")]


def test_a_whole_year_service_period_does_not_move_a_monthly_payment():
    """A purpose naming the year gives a year's period; the booking date stays the month."""
    case = _case("rise_ten_01_todo")
    year = ServicePeriod(start=date(2026, 1, 1), end=date(2026, 12, 31))
    allocations = [
        a.model_copy(update={"service_period": year}) if a.booking_date.year == 2026 else a
        for a in case.facts.allocations
    ]
    facts = case.facts.model_copy(update={"allocations": allocations})
    got = flat_rate_check(facts, case.today, plans=case.plans)
    assert got == flat_rate_check(case.facts, case.today, plans=case.plans)


def test_without_any_recurring_line_every_line_is_a_payment():
    case = _case("hausgeld_rise_three_rooms")
    allocations = [a.model_copy(update={"recurring": False}) for a in case.facts.allocations]
    facts = case.facts.model_copy(update={"allocations": allocations})
    got = flat_rate_check(facts, case.today, plans=case.plans)
    assert got.settlements == []
    now = got.levels[-1].rates[0]
    assert now.category is AllocationCategory.HAUSGELD_UMLAGEFAEHIG
    assert now.monthly == Decimal("195.00")


def test_electricity_never_triggers_even_a_large_rise():
    case = _case("electricity_rise_no_todo")
    allocations = [
        a.model_copy(update={"amount": Decimal("-900.00")}) if a.amount == Decimal("-90.00") else a
        for a in case.facts.allocations
    ]
    facts = case.facts.model_copy(update={"allocations": allocations})
    got = flat_rate_check(facts, case.today, plans=case.plans)
    assert got.tenancies[0].verdict is FlatRateVerdict.NONE
    assert got.tenancies[0].changes[3].change == Decimal("840.00")


@pytest.mark.rule
@pytest.mark.parametrize("case", LETTER.cases, ids=lambda c: c.id)
def test_flat_rate_letter_fixture(case):
    check_case = _case(case.check_case)
    got = flat_rate_letter(
        check_case.facts, check_case.today, case.tenancy_id, case.sent_on, plans=check_case.plans
    )
    want = (
        None
        if case.expect is None
        else FlatRateLetterFigures.model_validate(case.expect.model_dump())
    )
    assert got == want, case.id


def test_no_letter_for_a_tenancy_outside_the_check():
    case = _case("fall_lowers")
    assert flat_rate_letter(case.facts, case.today, uuid4(), case.today, plans=[]) is None


def test_a_fall_never_lowers_the_pauschale_below_zero():
    case = _case("fall_lowers")
    allocations = [
        a.model_copy(update={"amount": Decimal("-10.00")}) if a.amount == Decimal("-149.99") else a
        for a in case.facts.allocations
    ]
    facts = case.facts.model_copy(update={"allocations": allocations})
    tenancy_id = case.facts.tenancies[0].id
    got = flat_rate_letter(facts, case.today, tenancy_id, case.today, plans=[])
    assert got is not None
    assert (got.rise, got.new_pauschale, got.new_total) == (
        Decimal("-140.00"),
        Decimal("0.00"),
        Decimal("400.00"),
    )


def test_a_lone_insurance_line_is_a_yearly_premium():
    case = _case("hausgeld_rise_three_rooms")
    got = flat_rate_check(case.facts, case.today, plans=case.plans)
    assert got.levels[-1].rates[2].basis is RateBasis.YEARLY_PREMIUM


def test_a_later_plan_without_a_rise_does_not_name_its_start():
    """D155 (g5), amended after the review: the 2028 plan keeps the passable part at 140.00 and
    only the insurance rises (20.00 → 50.00 a month). The start is computed as before (the
    later of 1 December and the plan's 1 January), but plan_rise_from is None, so the letter
    does not say the higher costs come from the plan."""
    case = _case("plan_decided_rise_before_payment")
    [old, new] = case.plans
    plans = [
        old,
        new.model_copy(update={"passable_printed": None, "passable_hand": old.passable_hand}),
    ]
    insurance = next(
        a for a in case.facts.allocations if a.category is AllocationCategory.INSURANCE
    )
    higher = insurance.model_copy(
        update={
            "allocation_id": uuid4(),
            "booking_date": date(2027, 7, 15),
            "amount": Decimal("-600.00"),
        }
    )
    facts = case.facts.model_copy(update={"allocations": [*case.facts.allocations, higher]})
    tenancy_id = case.facts.tenancies[1].id  # Zimmer 2, half of the 30.00
    got = flat_rate_letter(facts, case.today, tenancy_id, date(2027, 10, 25), plans=plans)
    assert got is not None
    assert (got.rise, got.cost_from, got.starts_on) == (
        Decimal("15.00"),
        date(2028, 1, 1),
        date(2028, 1, 1),
    )
    assert got.plan_rise_from is None
    # the fixture's rise from the plan names it
    rise = flat_rate_letter(
        case.facts, case.today, tenancy_id, date(2027, 10, 25), plans=case.plans
    )
    assert rise is not None and rise.plan_rise_from == date(2028, 1, 1)

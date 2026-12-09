"""rules/performance/rest_of_year.month_plan (phase 10 §7.41 (b), D579): the flat's „Überschuss
im Monat“ is today's month as the forecast's bases expect it. Unit tests only; no YAML fixture of
its own: every case of tests/fixtures/phase10/rest_of_year.yaml checks that, with nothing paid,
it is exactly the forecast's rows of today's month. Sample figures."""

from datetime import date
from decimal import Decimal

import fixture_models_phase10 as phase10
import pytest

from hausbuch.rules.performance.rest_of_year import (
    CostLine,
    Entry,
    RentRow,
    Tenancy,
    month_plan,
    rest_of_year,
)
from hausbuch.schemas.allocation import AllocationCategory as C

FIXTURE = phase10.load("rest_of_year")


def _inputs(case):
    tenancies = [
        Tenancy(
            key=t.id,
            start=t.start,
            end=t.end,
            included=t.included,
            rents=[RentRow(r.from_, r.cold, r.nk) for r in t.rents],
        )
        for t in case.tenancies
    ]
    loans = {
        loan.id: [Entry(e.due_on, e.interest, e.principal) for e in loan.entries]
        for loan in case.loans
    }
    costs = [
        CostLine(c.category, c.last, c.amount, c.cadence, key=c.category.value, first=c.first)
        for c in case.costs
    ]
    return tenancies, loans, costs


@pytest.mark.parametrize("case", FIXTURE.cases, ids=[c.id for c in FIXTURE.cases])
def test_with_nothing_paid_it_is_the_forecasts_month(case):
    tenancies, loans, costs = _inputs(case)
    forecast = rest_of_year(
        case.today, case.first_month, tenancies, loans, [], costs, case.booked_from
    )
    plan = month_plan(case.today, case.first_month, tenancies, loans, costs)
    month = case.today.month
    want = [(r.category, r.amount, r.basis) for r in forecast.rows if r.month == month]
    assert [(r.category, r.amount, r.basis) for r in plan.rows] == want
    assert all(r.month == month for r in plan.rows)
    assert plan.net_cash == sum((r.amount for r in plan.rows), Decimal("0.00"))


def test_a_month_of_rent_rate_and_hausgeld_and_a_quarterly_cost_in_its_month():
    tenancies = [
        Tenancy(
            "t1",
            date(2026, 5, 1),
            None,
            [RentRow(date(2026, 5, 1), Decimal("520.00"), Decimal("110.00"))],
        ),
        Tenancy(
            "t2",
            date(2026, 5, 1),
            None,
            [RentRow(date(2026, 5, 1), Decimal("480.00"), Decimal("110.00"))],
        ),
        # Costs included in the rent: no Nebenkosten row.
        Tenancy(
            "t3",
            date(2026, 5, 1),
            None,
            [RentRow(date(2026, 5, 1), Decimal("85.00"), Decimal("12.00"))],
            included=True,
        ),
    ]
    loans = {
        "l1": [
            Entry(date(2026, m, 30), Decimal("690.00"), Decimal("392.00")) for m in range(10, 13)
        ]
    }
    costs = [
        CostLine(C.HAUSGELD_VERWALTUNG, date(2026, 11, 1), Decimal("-310.00"), 1, key="hg"),
        CostLine(C.GRUNDSTEUER, date(2026, 11, 15), Decimal("-60.00"), 3, key="gst"),
    ]
    november = month_plan(date(2026, 11, 20), 10, tenancies, loans, costs)
    assert (november.rent_in, november.umlagen_in) == (Decimal("1085.00"), Decimal("220.00"))
    assert november.loan_payments == Decimal("1082.00")
    assert november.other_costs == Decimal("370.00")  # Hausgeld + the quarter's Grundsteuer
    assert november.net_cash == Decimal("-147.00")
    december = month_plan(date(2026, 12, 31), 10, tenancies, loans, costs)
    assert december.other_costs == Decimal("310.00")  # the Grundsteuer's next month is February
    assert december.net_cash == Decimal("-87.00")


def test_before_the_first_month_nothing_is_expected_of_the_flat():
    tenancies = [
        Tenancy(
            "t1",
            date(2026, 10, 1),
            None,
            [RentRow(date(2026, 10, 1), Decimal("500.00"), Decimal("0.00"))],
        )
    ]
    plan = month_plan(date(2026, 9, 10), 10, tenancies, {}, [])
    assert (plan.rows, plan.months, plan.net_cash) == ((), (), Decimal("0.00"))

"""rules/performance/rest_of_year against tests/fixtures/phase10/rest_of_year.yaml (phase 10
§7.28 (f), (g), D388, D389)."""

from datetime import date
from decimal import Decimal

import fixture_models_phase10 as phase10
import pytest

from hausbuch.rules.performance.rest_of_year import (
    CostLine,
    Entry,
    Paid,
    RentRow,
    Tenancy,
    loan_rate,
    rest_of_year,
)

FIXTURE = phase10.load("rest_of_year")


@pytest.mark.parametrize("case", FIXTURE.cases, ids=[c.id for c in FIXTURE.cases])
def test_fixture(case):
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
    paid = [
        Paid(p.category, p.of, p.amount, month, (i, j))
        for i, p in enumerate(case.paid)
        for j, month in enumerate(p.months)
    ]
    costs = [
        CostLine(c.category, c.last, c.amount, c.cadence, key=c.category.value, first=c.first)
        for c in case.costs
    ]
    got = rest_of_year(
        case.today, case.first_month, tenancies, loans, paid, costs, case.booked_from
    )
    want = case.expect
    assert got.through_month == want.through_month
    assert list(got.months) == want.months
    assert [(r.month, r.category, r.amount, r.basis) for r in got.rows] == [
        (r.month, r.category, r.amount, r.basis) for r in want.rows
    ]
    assert got.rent_in == want.rent_in
    assert got.umlagen_in == want.umlagen_in
    assert got.loan_payments == want.loan_payments
    assert got.other_costs == want.other_costs
    assert got.net_cash == want.net_cash


@pytest.mark.parametrize("case", FIXTURE.loan_rates, ids=[c.id for c in FIXTURE.loan_rates])
def test_loan_rate(case):
    got = loan_rate((p.month, p.amount) for p in case.payments)
    assert got.months == case.expect.months
    assert got.rate == case.expect.rate


def test_sums_are_decimal_cents():
    got = rest_of_year(date(2026, 12, 7), 1, [], {}, {}, [])
    assert got.net_cash == Decimal("0.00") and str(got.net_cash) == "0.00"

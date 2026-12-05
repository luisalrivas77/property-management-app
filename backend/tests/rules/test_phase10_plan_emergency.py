"""Phase 10 §7.19 (c), D339: the walk's „Notfallmodus“ against plan_emergency.yaml."""

from datetime import date
from decimal import Decimal

import fixture_models_phase10 as phase10
import pytest

from hausbuch.rules.plan import levers as L
from hausbuch.rules.plan import projection as N
from hausbuch.rules.plan.projection import EMERGENCY_ORDER, Projection, paused, walk
from hausbuch.schemas.plan import HouseholdLevers

CASES = phase10.load("plan_emergency").cases


class _Plan:
    def __init__(self, key, asset_class, monthly):
        self.key = key
        self.asset_class = asset_class
        self.monthly = monthly


def _projection(case) -> Projection:
    basis = L.MonthBasis(
        newest_closed=case.newest_closed,
        mean_income=case.mean_income,
        mean_regular_spending=case.mean_regular_spending,
        mean_rental_cash=case.mean_rental_cash,
        buffer_percent=case.buffer_percent,
        planned_spending=case.planned_spending,
        planned_from=case.planned_from,
        planned_needs=case.planned_needs,
    )
    start = N.ProjectionStart(
        month_end=date(2027, 2, 28),
        bank=case.reserve_start,
        depot=Decimal("0.00"),
        crypto=Decimal("0.00"),
        property=Decimal("0.00"),
        loans=Decimal("0.00"),
        other_liabilities=Decimal("0.00"),
    )
    return Projection(
        basis=basis,
        start=start,
        reserve_start=case.reserve_start,
        plans=[_Plan(c.value, c, m) for c, m in case.plans.items()],
        flats={},
        levers=HouseholdLevers(income_changes=case.income_changes),
    )


@pytest.mark.parametrize("case", CASES, ids=[c.id for c in CASES])
def test_emergency_walk(case):
    got = walk(_projection(case), until=case.until)
    assert got.used_up == case.expect.used_up
    months = [
        {
            "month": m.month,
            "emergency": m.emergency,
            "paused_plans": m.paused_plans,
            "paused_wants": m.paused_wants,
            "reserve": m.reserve,
        }
        for m in got.months
    ]
    assert months == [e.model_dump() for e in case.expect.months]
    assert [e.month for e in got.emergency] == [
        m.month for m in case.expect.months if m.emergency
    ] + ([case.expect.used_up] if case.expect.used_up else [])


def test_the_order_is_data_plans_before_wants():
    assert EMERGENCY_ORDER == ("plans", "wants")
    assert paused(Decimal("500"), Decimal("400"), Decimal("1000")) is None
    assert paused(Decimal("100"), Decimal("400"), Decimal("1000")) == (
        Decimal("300"),
        Decimal("0"),
    )
    assert paused(Decimal("-500"), Decimal("400"), Decimal("1000")) == (
        Decimal("400"),
        Decimal("500"),
    )

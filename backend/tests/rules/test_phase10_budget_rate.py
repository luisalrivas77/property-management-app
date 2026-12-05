"""Phase 10 §7.18 (m): the savings rate's stretches count a saved fixed budget's total from its
first month, as the walk does (D321). Fixture: tests/fixtures/phase10/budget_rate.yaml
(invented figures)."""

from decimal import Decimal

import fixture_models_phase10 as phase10
import pytest

from hausbuch.rules.plan import spending as SP
from hausbuch.schemas.health import HouseholdMonth

RATE = phase10.load("budget_rate")


def _month(m) -> HouseholdMonth:
    # only the month, its income and its regular spending enter the rate
    return HouseholdMonth.model_construct(
        month=m.month, income=m.income, regular_spending=m.regular_spending
    )


@pytest.mark.parametrize("case", RATE.cases, ids=lambda c: c.id)
def test_rate_stretches_with_a_budget(case) -> None:
    window = [_month(m) for m in case.window]
    budget = case.budget

    def budget_of(month: str) -> Decimal | None:
        return budget.total if budget is not None and budget.from_month <= month else None

    got = SP.rate_segments(
        window,
        case.changes,
        {},
        case.income_changes,
        case.horizon_months,
        None,
        budget_of if budget is not None else None,
    )
    assert [(s.from_month, s.to_month, s.rate, s.regular_spending) for s in got] == [
        (e.from_month, e.to_month, e.rate, e.regular_spending) for e in case.expect
    ]

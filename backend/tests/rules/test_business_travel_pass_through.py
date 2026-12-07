"""Phase 4b §16.1 (D397) and §16.9 point 8: a business trip and its payback pass through.

A month with a Dienstreisen debit and credit gives the same household, budget, need and plan
spending figures as the month without them, while the account month counts both as money in and
out. It fails if `Relevance.PASS_THROUGH` is ever counted as income or spending."""

from decimal import Decimal
from uuid import uuid4

import pytest

from hausbuch.rules.account_month import AccountLine, month_flows
from hausbuch.rules.budget.budget import default_class, is_spending, month_codes, need_spending
from hausbuch.rules.budget.differences import compared_group, spending_group
from hausbuch.rules.budget.forecast import is_income
from hausbuch.rules.health.month import cashflow_rows, household_month
from hausbuch.rules.household import taxonomy as T
from hausbuch.rules.household.cashflow import month_cashflow
from hausbuch.rules.plan import spending as SP
from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.bank import TransactionAllocationStatus as S
from hausbuch.schemas.health import MonthLine
from hausbuch.schemas.household import Relevance

TRIP = C.HH_BUSINESS_TRAVEL


def _line(category: C, amount: str) -> MonthLine:
    return MonthLine(allocation_id=uuid4(), category=category, amount=Decimal(amount))


# sample figures: a salary, rent, groceries, a private flight, an investment
_BASE = [
    _line(C.HH_SALARY, "4000.00"),
    _line(C.HH_RENT, "-1200.00"),
    _line(C.HH_SUPERMARKET, "-500.00"),
    _line(C.HH_FLIGHTS, "-300.00"),
    _line(C.HH_INVESTMENT_SECURITIES, "-400.00"),
]
_TRIP = [_line(TRIP, "-600.00"), _line(TRIP, "450.00")]


def _figures(lines: list[MonthLine]) -> dict:
    cf = month_cashflow("2026-03", cashflow_rows(lines), saved=Decimal("0.00"))
    hm = household_month(cf, lines=lines)
    out = {k: v for k, v in hm.model_dump().items() if k != "sources"}
    out["cf.surplus"], out["cf.saved"], out["cf.rate"] = cf.surplus, cf.saved, cf.savings_rate
    out["cf.groups"] = {g.value: v for g, v in cf.spending_by_group.items()}
    out["month_codes"] = {c.value: v for c, v in month_codes(hm, lines).items()}
    out["plan.month_spending"] = {c.value: v for c, v in SP.month_spending(cf, lines).items()}
    out["need_spending"] = {c.value: v for c, v in need_spending(hm, lines, {}).items()}
    trip_ids = {t.allocation_id for t in _TRIP}
    out["sources_with_trip"] = sorted(k for k, ids in hm.sources.items() if trip_ids & set(ids))
    return out


@pytest.mark.rule
def test_household_budget_and_plan_figures_leave_the_trip_out():
    without, with_trip = _figures(_BASE), _figures(_BASE + _TRIP)
    moved = {k: (without[k], with_trip[k]) for k in without if without[k] != with_trip[k]}
    assert moved == {}
    assert with_trip["sources_with_trip"] == []


@pytest.mark.rule
def test_the_account_month_counts_the_trip_both_ways():
    def flows(lines: list[MonthLine]):
        return month_flows([AccountLine(x.amount, S.CONFIRMED, (x.category,)) for x in lines])

    before, after = flows(_BASE), flows(_BASE + _TRIP)
    assert after.incoming - before.incoming == Decimal("450.00")
    assert after.outgoing - before.outgoing == Decimal("600.00")
    assert (after.transfers_in, after.transfers_out) == (before.transfers_in, before.transfers_out)
    assert after.lines == before.lines + 2


@pytest.mark.rule
def test_the_code_is_neither_income_nor_spending():
    assert T.TAXONOMY[TRIP].relevance is Relevance.PASS_THROUGH
    assert not is_spending(TRIP) and not is_income(TRIP)
    assert default_class(TRIP) is None
    assert spending_group(TRIP) is None and compared_group(TRIP) is None
    assert not SP.counted(TRIP) and not SP.playable(TRIP)
    assert TRIP not in T.HOUSEHOLD_SPENDING and TRIP not in SP.members(C.HH_TRAVEL)

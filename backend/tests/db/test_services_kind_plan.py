"""The Plan row's reads (services/kind_plan.py; docs/phases/phase-10.md §7.14, mockups 33f
frames 1, 6–6c, 33g frames 1, 6, 6b, 33i frames 6, 6b): the levers' typed rates, adopted path
and split, the closed months from the plan's first month, and the purchases per kind booked in
them. The arithmetic is tests/rules/test_kind_plan.py. Invented amounts only."""

from datetime import date
from decimal import Decimal

import pytest
from db.test_services_net_worth import _account, _import
from db.test_services_net_worth_transit import CURRENT_IBAN, _book, _line

from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.enums import AccountKind
from hausbuch.schemas.plan import GoalPathLever, HouseholdLevers, InvestmentSplit, ValueChange
from hausbuch.schemas.portfolio import PlanWord
from hausbuch.services.kind_plan import kind_plans, with_plans
from hausbuch.services.portfolio_performance import assets_performance

pytestmark = pytest.mark.db

TODAY = date(2026, 11, 20)
D = Decimal


def _levers(path: bool = True) -> HouseholdLevers:
    levers = HouseholdLevers(
        value_change=ValueChange(depot=D("0.07"), crypto=D("0.10")),
        investment_split=InvestmentSplit(depot=D("80.0"), crypto=D("20.0")),
    )
    if not path:
        return levers
    # Only the fields the Plan row reads (a whole path: tests/db/test_goal_path.py)
    lever = GoalPathLever.model_construct(
        adopted_on=date(2026, 5, 1), monthly=D("1500.00"), investment_split=None
    )
    return levers.model_copy(update={"goal_path": lever})


def test_the_purchases_of_each_closed_month_against_the_plan(run, read, fresh_workspaces):
    ws, other = fresh_workspaces
    current = _account(
        run,
        ws,
        "Girokonto",
        AccountKind.BANK_CURRENT,
        iban=CURRENT_IBAN,
        opening="10000.00",
        on=date(2026, 4, 30),
    )
    paid = {5: "-1200.00", 6: "-1200.00", 7: "-1200.00", 8: "-1600.00", 9: "-1200.00"}

    def stored(ctx):
        statement = _import(ctx, current, date(2026, 5, 1), date(2026, 10, 31))
        return [_line(ctx, current, statement, date(2026, m, 3), a) for m, a in paid.items()]

    for tx, amount in zip(run(ws, stored), paid.values(), strict=True):
        _book(run, ws, tx, amount, C.HH_INVESTMENT_SECURITIES)

    performance = read(ws, assets_performance, TODAY)
    plans = read(ws, kind_plans, TODAY, _levers(), performance)
    etf, crypto = plans.values()
    assert etf is not None and crypto is not None
    # May (the day adopted is the 1st) to October, the newest closed month
    assert [m.month for m in etf.months] == [f"2026-{m:02d}" for m in range(5, 11)]
    assert [m.paid for m in etf.months] == [
        D("1200.00"),
        D("1200.00"),
        D("1200.00"),
        D("1600.00"),
        D("1200.00"),
        D("0.00"),
    ]
    assert (etf.planned, etf.paid, etf.missing) == (D("7200.00"), D("6400.00"), ["2026-10"])
    assert etf.rate == D("0.07") and etf.word is PlanWord.BEHIND
    # Nothing bought in crypto: every month below its 300 €
    assert (crypto.planned, crypto.paid, len(crypto.missing)) == (D("1800.00"), D("0.00"), 6)

    # Another workspace's purchases are not this one's; without a path only the rate counts.
    others = read(other, kind_plans, TODAY, _levers(), read(other, assets_performance, TODAY))
    assert all(p is not None and p.paid == D("0.00") for p in others.values())
    rate_only = read(ws, kind_plans, TODAY, _levers(path=False), performance)
    assert all(p is not None and p.months == [] and p.monthly is None for p in rate_only.values())


def test_no_levers_no_plan_row(read, fresh_workspaces):
    ws, _ = fresh_workspaces
    seen = read(ws, with_plans, TODAY, read(ws, assets_performance, TODAY))
    assert seen.etf_plan is None and seen.crypto_plan is None


def test_the_plan_for_each_kind_against_its_savings_plans():
    """GET /household-plan's read-only `plans_by_hand` (33g frame 10 step 2): the plan for
    funds (80 % of 1.500 € = 1.200 €) less the savings plans (600 € + 400 €) leaves 200 € a month
    by hand; crypto without a plan keeps its whole 300 €. No path or no split: nothing."""
    from uuid import uuid4

    from hausbuch.schemas.plan import PlanClass, SavingsPlan
    from hausbuch.services.plan import plans_by_hand

    def plan(monthly: str) -> SavingsPlan:
        account = uuid4()
        return SavingsPlan(
            key=str(account),
            destination_account_id=account,
            asset_class=PlanClass.DEPOT,
            monthly=D(monthly),
            months=[D(monthly)] * 3,
        )

    out = plans_by_hand(_levers(), [plan("600.00"), plan("400.00")])
    funds, crypto = out[PlanClass.DEPOT], out[PlanClass.CRYPTO]
    assert (funds.monthly, funds.share, funds.planned) == (D("1500.00"), D("80.0"), D("1200.00"))
    assert (funds.plans, funds.by_hand) == (D("1000.00"), D("200.00"))
    assert funds.planned - funds.plans == funds.by_hand
    assert (crypto.planned, crypto.plans, crypto.by_hand) == (D("300.00"), D("0.00"), D("300.00"))
    assert plans_by_hand(_levers(path=False), [plan("600.00")]) == {}
    no_split = _levers().model_copy(update={"investment_split": None})
    assert plans_by_hand(no_split, [plan("600.00")]) == {}

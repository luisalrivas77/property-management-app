"""The Plan row's reads (services/kind_plan.py; docs/phases/phase-10.md §7.14, mockups 33f
frames 1, 6–6c, 33g frames 1, 6, 6b, 33i frames 6, 6b): the levers' typed rates, adopted path
and split, the closed months from the plan's first month, and the purchases per kind booked in
them. The arithmetic is tests/rules/test_kind_plan.py. Invented amounts only."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from db.test_services_net_worth import _account, _import
from db.test_services_net_worth_transit import CURRENT_IBAN, _book, _line

from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.enums import AccountKind
from hausbuch.schemas.plan import (
    GoalPathLever,
    HouseholdLevers,
    InvestmentSplit,
    PlanClass,
    ValueChange,
)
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


def _path(adopted_on: date, monthly: str, anlegbar: str) -> GoalPathLever:
    """A whole adopted path (the fields services.adopted_paths reads), invented figures."""
    from hausbuch.schemas.plan import Goal, GoalKind, GoalPathState

    return GoalPathLever(
        adopted_on=adopted_on,
        state=GoalPathState.DOABLE_RATES,
        monthly=D(monthly),
        extra=D(monthly) - D(anlegbar),
        rate=D("0.070"),
        wants_budget_total=D("500.00"),
        goal=Goal(
            kind=GoalKind.NET_WORTH,
            target=D("200000.00"),
            due_month="2030-12",
            set_on=date(2026, 4, 1),
        ),
        value_change=ValueChange(depot=D("0.07"), crypto=D("0.10")),
        anlegbar=D(anlegbar),
        room=D("600.00"),
    )


def _rows(run, ws, *levers: HouseholdLevers, after=None, start: int = 0):
    """Default scenario rows, oldest first, each superseding the one before (D248), a day
    apart from 1 April + `start` days; returns the last row's id."""
    from sqlalchemy import insert

    from hausbuch.db.tables import household_scenario as scenario_table

    def write(ctx):
        before = after
        for n, lv in enumerate(levers, start=start):
            before = ctx.conn.execute(
                insert(scenario_table)
                .values(
                    workspace_id=ctx.workspace_id,
                    name="Basis",
                    is_default=True,
                    levers=lv.model_dump(mode="json"),
                    supersedes_id=before,
                    withdrawn=False,
                    created_at=datetime(2026, 4, 1, tzinfo=UTC) + timedelta(days=n),
                )
                .returning(scenario_table.c.id)
            ).scalar_one()
        return before

    return run(ws, write)


def test_the_paid_in_long_view_splits_at_the_plan_change(run, read, fresh_workspaces):
    """§7.27 (b), D379 (33f frame 10c): 1.500 € a month adopted on 1 May, 2.000 € on 1 Aug
    (80 % funds): May–July count the first plan's 1.200 €, August–October the second's
    1.600 €; the card's window counts from August only. The history is read from the default
    rows (services.adopted_paths, D378): a row before any path, the first plan twice (a save
    that carried it), then the second."""
    from hausbuch.services.adopted_paths import adopted_paths

    ws, _ = fresh_workspaces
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

    plain = _levers(path=False)
    first = plain.model_copy(update={"goal_path": _path(date(2026, 5, 1), "1500.00", "1200.00")})
    second = plain.model_copy(update={"goal_path": _path(date(2026, 8, 1), "2000.00", "1500.00")})
    last = _rows(run, ws, plain, first, first, second)

    history = read(ws, adopted_paths)
    assert [(h.adopted_on, h.monthly) for h in history] == [
        (date(2026, 5, 1), D("1500.00")),
        (date(2026, 8, 1), D("2000.00")),
    ]
    assert history[-1].same(second.goal_path) and not history[0].same(second.goal_path)

    performance = read(ws, assets_performance, TODAY)
    etf = read(ws, kind_plans, TODAY, second, performance)[PlanClass.DEPOT]
    assert etf is not None and etf.parts is not None
    assert [
        (p.since, p.first_month, p.months, p.monthly, p.planned, p.paid) for p in etf.parts
    ] == [
        (date(2026, 5, 1), "2026-05", 3, D("1200.00"), D("3600.00"), D("3600.00")),
        (date(2026, 8, 1), "2026-08", 3, D("1600.00"), D("4800.00"), D("2800.00")),
    ]
    assert (etf.started, etf.total_months, etf.total_planned, etf.total_paid) == (
        date(2026, 5, 1),
        6,
        D("8400.00"),
        D("6400.00"),
    )
    # the card's window: the newest plan's months only
    assert [m.month for m in etf.months] == ["2026-08", "2026-09", "2026-10"]
    assert (etf.planned, etf.paid) == (D("4800.00"), D("2800.00"))

    # a row without a path ends the run: the history restarts at the next adopted path
    _rows(run, ws, plain, second, after=last, start=10)
    again = read(ws, adopted_paths)
    assert [h.adopted_on for h in again] == [date(2026, 8, 1)]
    etf = read(ws, kind_plans, TODAY, second, read(ws, assets_performance, TODAY))[PlanClass.DEPOT]
    assert etf is not None and etf.parts is None and etf.started is None

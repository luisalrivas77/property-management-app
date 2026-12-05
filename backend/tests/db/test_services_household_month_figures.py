"""Haushalt › Monat's read-only figures (docs/phases/phase-10.md §7.14, mockup 33a) under
hausbuch_app and RLS: GET /household/differences' `figures` (income and regular spending
against their means, spending by group and code), GET /health/months' „Frei zum Anlegen“
(`free`, `invested`, `still_free`, `plan`, `plan_difference`) and GET /household-budget's
running estimate. Nothing is stored. Invented amounts only."""

from datetime import date
from decimal import Decimal

import pytest
from db.test_services_budget import TODAY, _private
from db.test_services_household_differences import _book, _months
from db.test_services_household_differences import world as world  # noqa: F401, the fixture

from hausbuch.schemas.allocation import AllocationCategory
from hausbuch.schemas.budget import BudgetTargets
from hausbuch.schemas.enums import AccountKind
from hausbuch.schemas.household import BudgetClass
from hausbuch.schemas.household import HouseholdGroup as G
from hausbuch.schemas.judgement import OneOffSpan
from hausbuch.schemas.plan import (
    Goal,
    GoalKind,
    GoalPathLever,
    GoalPathState,
    HouseholdLevers,
    HouseholdScenarioCreate,
    ValueChange,
)
from hausbuch.schemas.recurring import OneOffMarkRequest, SpendingMarkAnswer
from hausbuch.services import health, household_scenarios, judgements, spending_marks
from hausbuch.services.budget import household_budget
from hausbuch.services.household_differences import month_category_differences

pytestmark = pytest.mark.db

C = AllocationCategory


def _view(world, month: str):
    [one] = world.query(health.health_months, month, month, TODAY)
    return one


def _path(monthly: str) -> GoalPathLever:
    return GoalPathLever(
        adopted_on=date(2027, 4, 1),
        state=GoalPathState.DOABLE_RATES,
        monthly=Decimal(monthly),
        extra=Decimal("0.00"),
        rate=Decimal("0.060"),
        wants_budget_total=Decimal("0.00"),
        goal=Goal(
            kind=GoalKind.NET_WORTH,
            target=Decimal("100000.00"),
            due_month="2030-12",
            set_on=date(2027, 4, 1),
        ),
        value_change=ValueChange(depot=Decimal("0.06")),
        anlegbar=Decimal(monthly),
        room=Decimal("0.00"),
    )


def _scenario(world, levers: HouseholdLevers, monkeypatch=None) -> None:
    """The default scenario; a goal path is written as POST /household-goal/path/adopt would
    (its own tests are tests/db/test_goal_path.py), so the create command's guard is lifted."""
    if monkeypatch is not None:
        monkeypatch.setattr(household_scenarios, "_check_path", lambda *_: None)
    world.cmd(
        household_scenarios.create_scenario,
        HouseholdScenarioCreate(name="Basis", is_default=True, levers=levers),
    )


def test_a_closed_month_against_its_means_by_group_and_code(world):
    """December 2026: rent 1,100 € and a supermarket 384 € against the means of January to
    November (1,100 € and 300 €). The groups add up to the regular spending, which is the
    household month's, and the income is the household month's against its mean."""
    private = _private(world)
    _months(world, private, {(2026, 12): "-384.00"})
    got = world.query(month_category_differences, "2026-12", TODAY).figures
    month = _view(world, "2026-12").household
    assert got is not None
    assert (got.income, got.spending, got.one_off) == (
        month.income,
        month.regular_spending,
        month.one_off_spending,
    )
    assert got.spending == Decimal("1484.00")
    assert (got.spending_mean, got.spending_difference) == (Decimal("1400.00"), Decimal("84.00"))
    assert (got.income_mean, got.income_difference) == (month.income, Decimal("0.00"))
    assert sum((g.amount for g in got.groups), Decimal("0")) == got.spending
    by_group = {g.group: g for g in got.groups}
    groceries = by_group[G.GROCERIES]
    assert (groceries.amount, groceries.mean) == (Decimal("384.00"), Decimal("300.00"))
    [code] = groceries.codes
    assert (code.category, code.amount, code.mean) == (
        C.HH_SUPERMARKET,
        Decimal("384.00"),
        Decimal("300.00"),
    )
    assert got.groups[0].amount >= got.groups[-1].amount  # the largest first


def test_the_running_month_so_far(world):
    """April 2027 runs on TODAY with one supermarket payment of 400 €: its spending so far
    against the full means, the code's mean the one „Was diesen Monat anders ist“ shows."""
    private = _private(world)
    _months(world, private, {})
    _book(world, private, date(2027, 4, 5), "-400.00", C.HH_SUPERMARKET)
    answer = world.query(month_category_differences, "2027-04", TODAY)
    got = answer.figures
    assert got is not None and not answer.final
    assert (got.spending, got.spending_mean, got.spending_difference) == (
        Decimal("400.00"),
        Decimal("1400.00"),
        Decimal("-1000.00"),
    )
    [named] = answer.categories
    [group] = got.groups
    assert group.codes[0].mean == named.mean == Decimal("300.00")


def test_a_month_with_a_one_off(world, monkeypatch):
    """March 2027 buys a car for 14,500 € (a one-off code): it leaves the regular spending and
    the groups; „Frei zum Anlegen“ is the usual month's free cash less it, and the plan is
    compared with the usual month."""
    private = _private(world)
    _months(world, private, {})
    _book(world, private, date(2027, 3, 15), "-14500.00", C.HH_CAR_PURCHASE)
    _scenario(world, HouseholdLevers(goal_path=_path("1500.00")), monkeypatch)
    got = world.query(month_category_differences, "2027-03", TODAY).figures
    assert got is not None
    assert (got.one_off, got.spending) == (Decimal("14500.00"), Decimal("1400.00"))
    assert C.HH_CAR_PURCHASE not in {c.category for g in got.groups for c in g.codes}
    view = _view(world, "2027-03")
    h = view.household
    assert view.free == h.free_cash - Decimal("14500.00")
    assert view.invested == Decimal("0.00") and view.still_free == view.free
    assert (view.plan, view.plan_difference) == (
        Decimal("1500.00"),
        h.free_cash - Decimal("1500.00"),
    )


def test_fewer_than_three_closed_months_have_no_means(world):
    private = _private(world)
    _months(world, private, {})
    got = world.query(month_category_differences, "2026-03", TODAY).figures
    assert got is not None and got.spending == Decimal("1400.00")
    assert (got.income_mean, got.income_difference) == (None, None)
    assert (got.spending_mean, got.spending_difference) == (None, None)
    assert all(g.mean is None and all(c.mean is None for c in g.codes) for g in got.groups)


def test_a_month_without_a_plan_has_no_plan_line(world):
    private = _private(world)
    _months(world, private, {})
    view = _view(world, "2027-02")
    assert (view.plan, view.plan_difference) == (None, None)
    assert view.free == view.household.free_cash  # no one-off in February


def test_the_running_estimate_against_the_budget(world, monkeypatch):
    """April 2027 with needs 50 % + wants 30 % targets and an adopted path of 1,500 €: the
    estimate is the month's free cash so far less what the budget still allows."""
    private = _private(world)
    _months(world, private, {})
    _book(world, private, date(2027, 4, 1), "-1100.00", C.HH_RENT)
    _book(world, private, date(2027, 4, 6), "-150.00", C.HH_GROCERIES)
    _scenario(
        world,
        HouseholdLevers(
            budget_targets=BudgetTargets(needs_max=Decimal("50.0"), wants_max=Decimal("30.0")),
            budget_class_overrides={C.HH_GROCERIES: BudgetClass.WANT},
            goal_path=_path("1500.00"),
        ),
        monkeypatch,
    )
    running = world.query(household_budget, TODAY).running
    view = _view(world, "2027-04")
    assert running is not None and running.left > 0
    assert running.free == view.free
    assert running.estimate == running.free - running.left
    assert running.plan == Decimal("1500.00")
    assert running.plan_difference == running.estimate - Decimal("1500.00")
    # The needs part is half of the budget's 80 %: rent 1,100 € is the need, groceries a want.
    budget = world.query(household_budget, TODAY)
    assert budget.income is not None
    needs = (budget.income.monthly * Decimal("0.5")).quantize(Decimal("0.01"))
    assert (running.need, running.want) == (Decimal("1100.00"), Decimal("150.00"))
    assert running.need_left == needs - Decimal("1100.00")
    assert running.need_left + running.want_left == running.left
    assert running.need_budget == needs
    assert running.need_budget + running.want_budget == running.budget


def test_an_overspent_budget_raises_no_estimate(world):
    """The budget is overspent (left < 0): the estimate is the free cash so far, not more."""
    private = _private(world)
    _months(world, private, {})
    _book(world, private, date(2027, 4, 1), "-1100.00", C.HH_RENT)
    _book(world, private, date(2027, 4, 6), "-3000.00", C.HH_GROCERIES)
    _scenario(
        world,
        HouseholdLevers(
            budget_targets=BudgetTargets(needs_max=Decimal("50.0"), wants_max=Decimal("30.0")),
        ),
    )
    running = world.query(household_budget, TODAY).running
    assert running is not None and running.left < 0
    assert running.estimate == running.free
    assert (running.plan, running.plan_difference) == (None, None)


def test_the_groups_add_up_to_the_regular_spending_with_a_refund_and_a_marked_payment(world):
    """March 2027: a refund of 40 € lowers the spending, a supermarket payment marked one-off
    leaves it; the groups still add up to the household month's regular spending."""
    private = _private(world)
    _months(world, private, {})
    _book(world, private, date(2027, 3, 12), "40.00", C.HH_REFUND)
    big = _book(world, private, date(2027, 3, 20), "-250.00", C.HH_SUPERMARKET)
    world.cmd(
        spending_marks.record_one_off,
        OneOffMarkRequest(allocation_id=big, answer=SpendingMarkAnswer.ONE_OFF),
        TODAY,
    )
    got = world.query(month_category_differences, "2027-03", TODAY).figures
    month = _view(world, "2027-03").household
    assert got is not None and got.spending == month.regular_spending
    assert sum((g.amount for g in got.groups), Decimal("0")) == got.spending
    assert got.one_off == month.one_off_spending == Decimal("250.00")
    [marked] = [o for o in got.one_offs if o.month == "2027-03"]
    assert (marked.category, marked.amount) == (C.HH_SUPERMARKET, Decimal("250.00"))


def test_the_years_one_offs_by_month_and_code(world):
    """May 2027: a car in March (14,500 €) and electronics in May (2,100 €) are the year's
    one-offs, the largest first, summing to the household months' one-off spending; a
    one-off of 2026 is not in 2027's. The usual saving's mean runs over the baseline."""
    private = _private(world)
    _months(world, private, {})
    _book(world, private, date(2026, 12, 10), "-900.00", C.HH_ELECTRONICS)
    _book(world, private, date(2027, 3, 15), "-14500.00", C.HH_CAR_PURCHASE)
    _book(world, private, date(2027, 5, 3), "-2100.00", C.HH_ELECTRONICS)
    got = world.query(month_category_differences, "2027-05", TODAY.replace(month=5, day=20)).figures
    assert got is not None
    assert [(o.month, o.category, o.amount) for o in got.one_offs] == [
        ("2027-03", C.HH_CAR_PURCHASE, Decimal("14500.00")),
        ("2027-05", C.HH_ELECTRONICS, Decimal("2100.00")),
    ]
    year = sum(
        (_view(world, f"2027-{m:02d}").household.one_off_spending for m in range(1, 6)),
        Decimal("0"),
    )
    assert got.one_off_year == year == Decimal("16600.00")
    assert got.saved_mean is not None and got.saved_mean > 0
    # 16,600 € in months of the usual saving, to the nearest half.
    exact = got.one_off_year / got.saved_mean
    assert got.one_off_months is not None
    assert abs(got.one_off_months - exact) <= Decimal("0.25")
    assert got.one_off_months * 2 == (got.one_off_months * 2).to_integral_value()


def test_the_years_one_off_payments_add_up_to_the_years_figure(world):
    """§7.18 (n) 7: the year's panel lists every one-off payment of the year through the
    chosen month with how it was decided (GET /household/one-offs?span=year), and their total
    is the year's figure; the month's call lists the month's alone. The one-off of 2026 and a
    restaurant bill (eating out recurs by nature, never one-off by size) are not in it."""
    private = _private(world)
    _months(world, private, {})
    _book(world, private, date(2026, 12, 10), "-900.00", C.HH_ELECTRONICS)
    _book(world, private, date(2027, 3, 15), "-14500.00", C.HH_CAR_PURCHASE)
    _book(world, private, date(2027, 4, 2), "-1800.00", C.HH_RESTAURANT)
    _book(world, private, date(2027, 5, 3), "-2100.00", C.HH_ELECTRONICS)
    today = TODAY.replace(month=5, day=20)
    got = world.query(month_category_differences, "2027-05", today).figures
    assert got is not None
    year = world.query(judgements.month_one_offs, "2027-05", today, OneOffSpan.YEAR)
    assert (year.month, year.first_month) == ("2027-05", "2027-01")
    assert [(p.booked_on, p.amount, p.source) for p in year.payments] == [
        (date(2027, 5, 3), Decimal("2100.00"), "size"),
        (date(2027, 3, 15), Decimal("14500.00"), "size"),
    ]
    assert year.total == got.one_off_year == Decimal("16600.00")
    month = world.query(judgements.month_one_offs, "2027-05", today)
    assert month.first_month == "2027-05"
    assert [p.amount for p in month.payments] == [Decimal("2100.00")]


def test_the_groups_income_sources_and_the_windows_saving(world):
    """Mockup 33a v12: December 2026's groups with their difference, whether „Anders als
    sonst“ names them and their share of the income (frames 1, 9, 14); the income by source
    with the rental result as its own row (frame 10); and January to November's saving with
    and without June's car (frame 21)."""
    private = _private(world)
    _months(world, private, {(2026, 12): "-384.00"})
    _book(world, private, date(2026, 6, 15), "-14500.00", C.HH_CAR_PURCHASE)
    answer = world.query(month_category_differences, "2026-12", TODAY)
    got = answer.figures
    assert got is not None and got.income_sources is not None
    by_group = {g.group: g for g in got.groups}
    groceries = by_group[G.GROCERIES]
    assert (groceries.difference, groceries.named) == (Decimal("84.00"), True)
    assert groceries.income_share == (Decimal("384.00") / got.income).quantize(Decimal("0.0001"))
    assert all(g.named is False for g in got.groups if g.group is not G.GROCERIES)

    month = _view(world, "2026-12").household
    assert sum(s.amount for s in got.income_sources) == got.income == month.income
    sources = {s.category: s for s in got.income_sources}
    assert set(sources) == {C.HH_SALARY, None}
    assert (sources[C.HH_SALARY].amount, sources[C.HH_SALARY].mean) == (
        Decimal("3100.00"),
        Decimal("3100.00"),
    )
    assert sources[None].amount == month.rental_result

    saving = got.window_saving
    assert saving is not None and saving.months == answer.baseline
    reads = [_view(world, m).household for m in saving.months]
    assert saving.income == sum(r.income for r in reads)
    assert saving.one_off == Decimal("14500.00")
    assert saving.saved == sum(r.saved for r in reads)
    assert saving.saved_regular == saving.saved + Decimal("14500.00")
    assert saving.rate is not None and saving.rate_regular is not None
    assert saving.rate < saving.rate_regular


def test_where_the_month_went_and_where_money_came_from(world):
    """Mockup 33a v12 frames 19, 20: March 2027's `invested` by the Tagesgeld it went to and
    by the Geldanlage code booked without an own account, adding up to it, and the money
    moved back from the Tagesgeld to the current account in the month."""
    from db.test_services_private_matching import PRIVATE_IBAN
    from db.test_services_transfers import SAVINGS_IBAN, _match, _savings

    private = _private(world)
    savings = _savings(world)
    _months(world, private, {})
    pairs = [(date(2027, 3, 5), "450.00", True), (date(2027, 3, 20), "200.00", False)]
    for day, amount, to_savings in pairs:
        sign_private, sign_savings = ("-", "") if to_savings else ("", "-")
        out = private.line(day, f"{sign_private}{amount}", iban=SAVINGS_IBAN, purpose="Sparen")
        into = savings.line(day, f"{sign_savings}{amount}", iban=PRIVATE_IBAN, purpose="Sparen")
        for tx in (out, into):
            _match(world, tx)
    _book(world, private, date(2027, 3, 10), "-120.00", C.HH_INVESTMENT_CRYPTO)
    view = _view(world, "2027-03")
    assert view.invested == Decimal("570.00")
    assert view.invested_to is not None and view.withdrawn_from is not None
    assert [(m.account_id, m.category, m.amount) for m in view.invested_to] == [
        (savings.account_id, None, Decimal("450.00")),
        (None, C.HH_INVESTMENT_CRYPTO, Decimal("120.00")),
    ]
    assert [(m.account_id, m.account_kind, m.amount) for m in view.withdrawn_from] == [
        (savings.account_id, AccountKind.BANK_SAVINGS, Decimal("200.00"))
    ]
    assert view.late_bookings is None  # no snapshot

"""POST /household-plan/play-effects' service (phase 10 §7.14, mockup 33e version 23):
services.play_effects. The budget after „Als Budget übernehmen“ is held equal to what
services.fixed_budget.adopt_changes then writes; the reserve's dip walks rules.plan.paths'
`as_is` row; the year ends split the projection's change; the save date is the first row
holding the budget; the months over plan are GET /household-budget/fixed?month='s judgements
counted. The worlds are tests/db/test_fixed_budget.py's (invented payees and amounts)."""

from datetime import date
from decimal import Decimal

import pytest
from db.matching_support import World
from db.test_fixed_budget import BAKERIES, LASTING, _clothing, _saved
from db.test_goal_path import _save
from db.test_goal_tracking import _follow, _series
from db.test_household_goal import _goal
from db.test_plan_inputs import _projected
from db.test_services_health import _book
from db.test_services_health_snapshots import NOW, TODAY

from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.budget import BudgetJudgementWord
from hausbuch.schemas.plan import OneOff, PlanMonth, SpendingChange, ValueChange
from hausbuch.services import fixed_budget as FBS
from hausbuch.services import household_scenarios
from hausbuch.services import play_effects as service
from hausbuch.services.plan_inputs import PlanInputs

pytestmark = pytest.mark.db

EUR = Decimal
ZERO = EUR("0.00")
TRIP = SpendingChange(
    code=C.HH_RESTAURANT, monthly=EUR("100.00"), from_month="2027-04", to_month="2027-06"
)


@pytest.fixture
def world(app_engine, fresh_workspaces) -> World:
    w = World(app_engine, fresh_workspaces[0], now=NOW)
    _, private = _projected(w, groceries=True)
    for month, amount, name in BAKERIES:
        _book(w, private.line(date(2027, month, 12), amount, name=name), amount, C.HH_BAKERY)
    _clothing(w, private)
    _series(w)
    _follow(w, None, goal=_goal("100000.00"))
    return w


def _default(w: World):
    return w.query(household_scenarios.default_scenario)


def _effects(w: World, **update):
    levers = _default(w).levers.model_copy(update=update)
    return w.query(service.play_effects, TODAY, levers)


def _written_side(w: World):
    """The budget adopt_changes wrote, as GET /household-budget/fixed's sides count it."""
    row = _default(w)
    r = w.query(lambda conn: FBS.budget_reads(conn, TODAY, row, PlanInputs(conn, TODAY)))
    return FBS._side(r, FBS.counted(r, row.levers.budget))


def test_the_budget_after_adopt_without_a_saved_budget_is_what_adopt_writes(world):
    assert _effects(world).budget is None  # nothing lasting to fold
    assert _effects(world, spending_changes=[TRIP]).budget is None  # a what-if only
    preview = _effects(world, spending_changes=[LASTING, TRIP]).budget
    assert preview is not None
    assert [(c.key, c.after) for c in preview.changes] == [(C.HH_GROCERIES, EUR("10.00"))]
    assert preview.after.total - preview.before.total == preview.changes[0].difference
    assert preview.after.saving - preview.before.saving == -preview.changes[0].difference

    _save(world, spending_changes=[LASTING, TRIP])
    world.cmd(FBS.adopt_changes)
    assert preview.after == _written_side(world)


def test_the_budget_after_adopt_on_a_saved_budget_is_what_adopt_writes(world):
    restaurant = next(
        f.key
        for f in world.query(FBS.fixed_budget, TODAY, None, None).proposal.fixed
        if f.category is C.HH_RESTAURANT
    )
    _saved(world, {"hh_groceries": "30.00", "hh_clothing": "6.00"}, cancelled=[restaurant])
    change = SpendingChange(code=C.HH_CLOTHING, monthly=EUR("8.00"), from_month="2027-04")
    preview = _effects(world, spending_changes=[change]).budget
    assert preview is not None
    assert [(c.key, c.before, c.after) for c in preview.changes] == [
        (C.HH_CLOTHING, EUR("6.00"), EUR("8.00"))
    ]
    _save(world, spending_changes=[change])
    world.cmd(FBS.adopt_changes)
    assert preview.after == _written_side(world)


def test_a_drafted_one_off_moves_neither_side_of_the_budget(world):
    """Both sides read the typed levers, so they differ only by the fold."""
    one_off = OneOff(month="2027-05", amount=EUR("-500.00"))
    plain = _effects(world, spending_changes=[LASTING]).budget
    with_one = _effects(world, spending_changes=[LASTING], one_offs=[one_off]).budget
    assert plain is not None and with_one is not None
    assert with_one.after.saving - with_one.before.saving == plain.after.saving - (
        plain.before.saving
    )


def test_the_save_date_is_the_first_row_holding_the_budget(world):
    assert _effects(world).budget_saved_at is None
    first = _saved(world, {"hh_groceries": "30.00"})
    _save(world, spending_changes=[TRIP])  # another lever saved: the budget's date stays
    effects = _effects(world)
    assert effects.budget_saved_at == first.created_at
    later = _saved(world, {"hh_groceries": "25.00"})
    assert _effects(world).budget_saved_at == later.created_at


def test_the_months_over_plan_are_the_judgements_counted(world):
    """A line over the closed months January to March 2027 (the budget saved from April,
    so the service's own count is 0 months; counted here from January), against GET
    /household-budget/fixed?month= for each."""
    _saved(world, {"hh_groceries": "30.00", "hh_clothing": "6.00"})
    assert all(k.months == 0 for k in _effects(world).kept_lines)
    row = _default(world)
    saved = row.levers.budget

    def counted(conn):
        inputs = PlanInputs(conn, TODAY)
        return service.kept_lines(
            FBS.budget_reads(conn, TODAY, row, inputs), inputs, saved, "2027-01"
        )

    lines = {k.key: k for k in world.query(counted)}
    for key in (C.HH_GROCERIES, C.HH_CLOTHING):
        over = 0
        for month in ("2027-01", "2027-02", "2027-03"):
            judged = world.query(FBS.fixed_budget, TODAY, None, month).judgement
            word = next((j.word for j in judged if j.key is key), None)
            over += word is BudgetJudgementWord.OVER
        assert (lines[key].over, lines[key].months) == (over, 3)
    assert lines[C.HH_CLOTHING].over == 2  # 20.00 and 11.80 above 6.00


def _month(month: str, investable: str) -> PlanMonth:
    return PlanMonth(
        month=month, flat=EUR("0.00"), free=EUR(investable), investable=EUR(investable)
    )


def test_the_reserve_dip_from_the_one_offs_month():
    months = [
        _month("2027-04", "100.00"),
        _month("2027-05", "-900.00"),  # the one-off
        _month("2027-06", "100.00"),
        _month("2027-07", "900.00"),
        _month("2027-08", "100.00"),
    ]
    # the month's one-off (D343: never a start of „Notfallmodus“, so the plan runs that month)
    kitchen = [OneOff(month="2027-05", amount=EUR("-1000.00"))]
    dip = service.reserve_dip(
        EUR("1000.00"), EUR("1000.00"), EUR("50.00"), months, "2027-05", kitchen
    )
    assert dip is not None
    assert (dip.month, dip.low, dip.full_again) == ("2027-05", EUR("100.00"), "2027-07")
    # no fall in the one-off's month, or a month outside the walk: none
    assert service.reserve_dip(EUR("1000.00"), EUR("1000.00"), ZERO, months, "2027-04") is None
    assert service.reserve_dip(EUR("1000.00"), EUR("1000.00"), ZERO, months, "2030-01") is None


def test_the_dip_starts_at_the_first_expense_not_a_refund_before_it(world):
    refund = OneOff(month="2027-04", amount=EUR("200.00"))
    kitchen = OneOff(month="2027-05", amount=EUR("-5000.00"))
    assert _effects(world, one_offs=[refund]).reserve_dip is None
    dip = _effects(world, one_offs=[refund, kitchen]).reserve_dip
    assert dip is not None
    assert dip.month >= "2027-05" and dip.low < dip.start


def test_the_year_ends_split_into_the_projections_change(world):
    """With both classes' rates typed and the restaurant's 300 € cut (so the reserve lasts and
    the walk reaches its Decembers); the typed draft keeps 100 € of it."""
    cut = SpendingChange(code=C.HH_RESTAURANT, monthly=ZERO, from_month="2027-04")
    rates = ValueChange(depot=EUR("0.050"), crypto=EUR("0.080"))
    _save(world, value_change=rates, spending_changes=[cut])
    same = _effects(world).year_ends
    assert same and all(y.total_less == ZERO for y in same)
    more = cut.model_copy(update={"monthly": EUR("100.00")})
    less = _effects(world, spending_changes=[more]).year_ends
    for y in less:
        assert y.paid_in_less + y.on_accounts_less + y.return_less + y.other_less == y.total_less
    assert less[-1].total_less > ZERO

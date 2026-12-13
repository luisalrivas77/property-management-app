"""GET /household-budget's fixed payments inside Notwendiges and Wünsche on the database
(docs/phases/phase-10.md §7.10 (c), D300): each class's fixed means and variable rest add up
to its line's monthly figure, a fixed row is a series GET /household/recurring lists and is
keyed by its oldest payment's id, a series hidden as „kein Abo“ moves into the variable part,
and the kept read equals the computation with the store bypassed, cold and warm. The
arithmetic is tests/fixtures/phase10/budget_fixed.yaml; invented payees and amounts only."""

from datetime import date
from decimal import Decimal

import pytest
from db.test_plan_inputs import _counted
from db.test_services_recurring import (  # noqa: F401  (fixtures)
    STREAMING,
    TODAY,
    _booked,
    _household,
    private,
    world,
)

from hausbuch.schemas.allocation import AllocationCategory
from hausbuch.schemas.budget import BudgetLineKey as L
from hausbuch.schemas.recurring import SeriesMarkRequest, SpendingMarkAnswer
from hausbuch.services import plan_inputs, recurring, spending_marks
from hausbuch.services.budget import household_budget

pytestmark = pytest.mark.db

C = AllocationCategory


@pytest.fixture(autouse=True)
def _fresh_store():
    plan_inputs.clear()
    yield
    plan_inputs.clear()


def _lines(view):
    return {line.key: line for line in view.lines}


def _uncached(world):  # noqa: F811
    with plan_inputs.bypass():
        return world.query(household_budget, TODAY)


def test_fixed_and_variable_add_up_to_each_class(world, private):  # noqa: F811
    _household(world, private)
    view = world.query(household_budget, TODAY)
    lines = _lines(view)
    assert view.window.months[-1] == "2027-03"
    for key in (L.NEED, L.WANT):
        line = lines[key]
        assert line.fixed is not None and line.variable is not None
        assert sum((f.mean for f in line.fixed), line.variable) == line.monthly
        # „fest X“ is served, so the screen sums nothing (D269)
        assert line.fixed_monthly == line.monthly - line.variable
    for key in lines.keys() - {L.NEED, L.WANT}:
        assert lines[key].fixed is None and lines[key].variable is None
        assert lines[key].fixed_monthly is None

    listed = {s.sources[0]: s for s in world.query(recurring.recurring_payments, TODAY).series}
    (streaming,) = lines[L.WANT].fixed
    assert streaming.key in listed and listed[streaming.key].label == STREAMING
    assert (streaming.monthly, streaming.mean) == (Decimal("12.99"), Decimal("12.99"))
    assert streaming.category is C.HH_STREAMING
    (groceries,) = lines[L.NEED].fixed  # 180 € a month at one market: a series too
    assert (groceries.monthly, groceries.mean) == (Decimal("180.00"), Decimal("180.00"))
    assert groceries.key in listed
    # the workshop bill is no series: it stays in the variable part of Notwendiges
    assert lines[L.NEED].variable == lines[L.NEED].monthly - Decimal("180.00")
    assert lines[L.WANT].variable == lines[L.WANT].monthly - Decimal("12.99")


def test_variabel_by_group_is_each_groups_mean_less_its_fixed_means(world, private):  # noqa: F811
    """Phase 10 §7.56 2, D662: „Variabel“'s rows are served, largest first, and add up to the
    line's variable part; a group holding a fixed payment shows its mean less that payment's."""
    _household(world, private)
    lines = _lines(world.query(household_budget, TODAY))
    for key in (L.NEED, L.WANT):
        line = lines[key]
        assert line.variable_groups is not None and line.group_means is not None
        assert sum((g.monthly for g in line.variable_groups), Decimal("0.00")) == line.variable
        monthly = [g.monthly for g in line.variable_groups]
        assert monthly == sorted(monthly, reverse=True)
        means = {g.group: g.monthly for g in line.group_means}
        fixed: dict = {}
        for payment in line.fixed or []:
            group = next(c.group for c in line.codes if c.category is payment.category)
            fixed[group] = fixed.get(group, Decimal("0.00")) + payment.mean
        for g in line.variable_groups:
            zero = Decimal("0.00")
            assert g.monthly == means.get(g.group, zero) - fixed.get(g.group, zero)
    (streaming,) = lines[L.WANT].fixed or []
    media = next(c.group for c in lines[L.WANT].codes if c.category is streaming.category)
    shown = {g.group: g.monthly for g in lines[L.WANT].variable_groups or []}
    mean = {g.group: g.monthly for g in lines[L.WANT].group_means or []}[media]
    assert shown[media] == mean - Decimal("12.99")
    for key in lines.keys() - {L.NEED, L.WANT}:
        assert lines[key].variable_groups is None


def test_a_hidden_series_moves_to_the_variable_part(world, private):  # noqa: F811
    _household(world, private)
    before = _lines(world.query(household_budget, TODAY))[L.WANT]
    (row,) = before.fixed
    (series,) = [
        s
        for s in world.query(recurring.recurring_payments, TODAY).series
        if s.sources[0] == row.key
    ]
    world.cmd(
        spending_marks.record_series,
        SeriesMarkRequest(
            key=series.key, interval=series.interval, answer=SpendingMarkAnswer.HIDDEN
        ),
    )
    after = _lines(world.query(household_budget, TODAY))[L.WANT]  # the kept parts moved on
    assert after.fixed == []
    assert after.monthly == before.monthly  # the class figure is the Budget's, unchanged
    assert after.variable == before.monthly
    assert world.query(household_budget, TODAY) == _uncached(world)


def test_the_read_equals_the_uncached_computation_cold_and_warm(world, private):  # noqa: F811
    _household(world, private)
    want = _uncached(world)
    assert any(line.fixed for line in want.lines)
    plan_inputs.clear()
    assert world.query(household_budget, TODAY) == want  # cold
    assert world.query(household_budget, TODAY) == want  # warm
    _booked(
        world,
        private.line(date(2027, 3, 21), "-9.99", name="Neuer Dienst"),
        "-9.99",
        C.HH_STREAMING,
    )
    changed = world.query(household_budget, TODAY)
    assert changed != want
    assert changed == _uncached(world)


def test_the_recurring_reads_are_kept_per_data_version(world, private):  # noqa: F811
    """A warm read sends no statement for the series' inputs: the private lines, the answers
    and each account's reach are kept with the months' reads (services.plan_inputs)."""
    _household(world, private)
    with _counted(world) as cold:
        first = world.query(household_budget, TODAY)
    with _counted(world) as warm:
        again = world.query(household_budget, TODAY)
    assert again == first
    with plan_inputs.bypass(), _counted(world) as uncached:
        world.query(household_budget, TODAY)
    assert warm[0] < cold[0] and warm[0] < uncached[0]


def test_the_fixed_card_number_is_the_sum_of_its_rows(world, private):  # noqa: F811
    """§7.51 1 (D651): the fixed payments card's number is what its rows show, each series'
    monthly amount now, not the window's mean; a subscription that started at the end of the
    window counts at its full price, its mean stays the budget's (fixed + variable = monthly)."""
    _household(world, private)
    # a new plan from the window's last month: 24 € on 5 Feb, 5 Mar and 5 Apr 2027 (three
    # payments make a monthly series, D296); two of them in the window Apr 2026 – Mar 2027
    for day in (date(2027, 2, 5), date(2027, 3, 5), date(2027, 4, 5)):
        _booked(
            world,
            private.line(day, "-24.00", name="Lernplattform Neuanfang"),
            "-24.00",
            C.HH_STREAMING,
        )
    lines = _lines(world.query(household_budget, TODAY))
    for key in (L.NEED, L.WANT):
        line = lines[key]
        assert line.fixed is not None and line.fixed_rest is not None
        assert line.fixed_now == sum((f.monthly for f in line.fixed), Decimal("0.00"))
        assert line.fixed_now_shown == line.fixed_now + line.fixed_rest
        # the budget's arithmetic is unchanged (D269)
        assert line.fixed_shown == line.fixed_monthly + line.fixed_rest
        assert line.fixed_shown + line.variable_shown == line.monthly
    want = lines[L.WANT]
    (new,) = [f for f in want.fixed if f.label != STREAMING]
    assert new.monthly == Decimal("24.00")
    assert new.mean < new.monthly  # two payments in a window of twelve months
    assert want.fixed_now == Decimal("36.99")  # 12,99 € streaming + 24 € the new plan
    assert want.fixed_now_shown > want.fixed_shown
    assert world.query(household_budget, TODAY) == _uncached(world)

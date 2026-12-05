"""services.budget under hausbuch_app and RLS (docs/phases/phase-10.md §6, D273): the Budget
read from the same window and the same household months as GET /health, so Sparen ÷ E is the
Sparquote /health shows, and the scenario's targets and class overrides are the ones read.
Invented amounts only."""

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from db.matching_support import World
from db.test_services_private_matching import Private
from sqlalchemy import update

from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import statement_import as import_table
from hausbuch.schemas.allocation import (
    AllocationCategory,
    AllocationDraft,
    AllocationMethod,
    AllocationSet,
)
from hausbuch.schemas.budget import BudgetLineKey as L
from hausbuch.schemas.budget import BudgetTargets
from hausbuch.schemas.household import BudgetClass
from hausbuch.schemas.plan import HouseholdLevers, HouseholdScenarioCreate
from hausbuch.services import allocations, health, household_scenarios
from hausbuch.services.budget import household_budget
from hausbuch.services.errors import NotFoundError

pytestmark = pytest.mark.db

C = AllocationCategory
NOW = datetime(2027, 4, 10, 8, 0, tzinfo=UTC)
TODAY = date(2027, 4, 10)


@pytest.fixture
def world(app_engine, fresh_workspaces) -> World:
    w = World(app_engine, fresh_workspaces[0], now=NOW)
    with workspace_transaction(w.engine, w.ws) as conn:
        conn.execute(
            update(import_table)
            .where(import_table.c.id == w.import_id)
            .values(first_booking_on=date(2026, 1, 1), last_booking_on=date(2027, 3, 31))
        )
    return w


def _private(world: World) -> Private:
    private = Private(world)
    with workspace_transaction(world.engine, world.ws) as conn:
        conn.execute(
            update(import_table)
            .where(import_table.c.id == private.import_id)
            .values(first_booking_on=date(2026, 1, 1), last_booking_on=date(2027, 3, 31))
        )
    return private


def _booked(world: World, booked: date, amount: str, category: C, on=None) -> None:
    """A line of the rental account, or of `on` (a Private account), booked and confirmed. The
    private rent carries its landlord's name, so it reads as a regular payment (phase 10 D334)."""
    name = "Vermieterin Beispiel" if category is C.HH_RENT else None
    tx = (on or world).line(booked, amount, name=name)
    world.cmd(
        allocations.record_set,
        AllocationSet(
            transaction_id=tx,
            allocations=[AllocationDraft(amount=Decimal(amount), category=category)],
            method=AllocationMethod.USER,
            confidence=Decimal("1.000"),
        ),
        confirm=True,
        auto=False,
    )


def test_the_budget_reads_health_s_window_and_rate(world):
    private = _private(world)
    for month, rent, repair, salary, groceries, restaurant in (
        (1, "950.00", "-120.37", "3100.00", "-412.19", "-61.40"),
        (2, "950.00", "0.00", "3100.00", "-388.05", "0.00"),
        (3, "975.00", "-333.33", "3150.00", "-455.71", "-98.30"),
    ):
        _booked(world, date(2027, month, 3), rent, C.RENT_COLD)
        if repair != "0.00":
            _booked(world, date(2027, month, 15), repair, C.REPAIRS)
        _booked(world, date(2027, month, 27), salary, C.HH_SALARY, on=private)
        _booked(world, date(2027, month, 1), "-1100.00", C.HH_RENT, on=private)
        _booked(world, date(2027, month, 9), groceries, C.HH_GROCERIES, on=private)
        if restaurant != "0.00":
            _booked(world, date(2027, month, 20), restaurant, C.HH_RESTAURANT, on=private)

    view = world.query(household_budget, TODAY)
    figures = world.query(health.health, TODAY)
    assert view.window == figures.window and view.window.months[-1] == "2027-03"
    assert view.scenario_id is None and view.targets == BudgetTargets()
    assert view.income is not None and view.income.total > 0
    saving = next(li for li in view.lines if li.key is L.SAVING)
    assert figures.savings_rate is not None and figures.savings_rate.rate is not None
    assert saving.share == figures.savings_rate.rate  # D273
    assert saving.total == figures.savings_rate.saved
    assert view.income.total == figures.savings_rate.income
    need = next(li for li in view.lines if li.key is L.NEED)
    assert need.total > 0 and view.housing is not None and view.housing.total > 0
    for row in view.months:  # the identity per month
        assert row.need + row.want + row.one_off + row.uncategorized + row.saving == row.income
    assert all(li.mark is None for li in view.lines)  # no target saved, no mark (D274)


def test_the_scenario_s_targets_and_overrides(world):
    private = _private(world)
    for month in (1, 2, 3):
        _booked(world, date(2027, month, 3), "950.00", C.RENT_COLD)
        _booked(world, date(2027, month, 27), "3100.00", C.HH_SALARY, on=private)
        _booked(world, date(2027, month, 1), "-1100.00", C.HH_RENT, on=private)
        _booked(world, date(2027, month, 9), "-400.00", C.HH_GROCERIES, on=private)
    levers = HouseholdLevers(
        budget_targets=BudgetTargets(needs_max=Decimal("50.0"), saving_min=Decimal("20.0")),
        budget_class_overrides={C.HH_GROCERIES: BudgetClass.WANT},
    )
    row = world.cmd(
        household_scenarios.create_scenario,
        HouseholdScenarioCreate(name="Basis", is_default=True, levers=levers),
    )
    for named in (None, row.id):
        view = world.query(household_budget, TODAY, named)
        assert view.scenario_id == row.id and view.targets == levers.budget_targets
        want = next(li for li in view.lines if li.key is L.WANT)
        groceries = next(c for c in want.codes if c.category is C.HH_GROCERIES)
        assert groceries.overridden and groceries.budget_class is BudgetClass.WANT
        marked = {li.key: li.mark for li in view.lines}
        assert marked[L.NEED] is not None and marked[L.SAVING] is not None
        assert marked[L.WANT] is None  # no target for wants
        assert {m.colour.value for m in marked.values() if m} <= {"green", "amber"}


def test_an_unknown_or_foreign_scenario_is_not_found(world, app_engine, fresh_workspaces):
    row = world.cmd(
        household_scenarios.create_scenario, HouseholdScenarioCreate(name="Basis", is_default=True)
    )
    other = World(app_engine, fresh_workspaces[1], now=NOW)
    with pytest.raises(NotFoundError):
        other.query(household_budget, TODAY, row.id)


def test_the_running_month_against_the_targets(world):
    """Phase 10 §7.14 (Übersicht's „Monatsbudget … übrig“): April, running on 10 Apr, against
    needs 50 % + wants 30 % of the window's mean income; its rent a need, its groceries a want
    by the scenario's override, as the Budget places them. No wants target, no running month."""
    private = _private(world)
    for month in (1, 2, 3):
        _booked(world, date(2027, month, 3), "950.00", C.RENT_COLD)
        _booked(world, date(2027, month, 27), "3100.00", C.HH_SALARY, on=private)
        _booked(world, date(2027, month, 1), "-1100.00", C.HH_RENT, on=private)
    _booked(world, date(2027, 4, 1), "-1100.00", C.HH_RENT, on=private)
    _booked(world, date(2027, 4, 6), "-150.00", C.HH_GROCERIES, on=private)
    assert world.query(household_budget, TODAY).running is None  # no targets at all
    levers = HouseholdLevers(
        budget_targets=BudgetTargets(needs_max=Decimal("50.0"), wants_max=Decimal("30.0")),
        budget_class_overrides={C.HH_GROCERIES: BudgetClass.WANT},
    )
    world.cmd(
        household_scenarios.create_scenario,
        HouseholdScenarioCreate(name="Basis", is_default=True, levers=levers),
    )
    view = world.query(household_budget, TODAY)
    assert view.income is not None and view.running is not None
    budget = (view.income.monthly * Decimal("0.8")).quantize(Decimal("0.01"))
    assert view.running.month == "2027-04" and view.running.budget == budget
    assert (view.running.need, view.running.want) == (Decimal("1100.00"), Decimal("150.00"))
    assert view.running.left == budget - Decimal("1250.00")


def test_the_running_month_forecast(world):
    """Phase 10 §7.14, D319: on 10 Apr the salary (paid on the 27th) and the flat's rent (on
    the 3rd, not yet in) count their means over January to March; the own rent, booked, its
    real figure; groceries, below their mean so far, their mean. A closed month gets none."""
    private = _private(world)
    for month in (1, 2, 3):
        _booked(world, date(2027, month, 3), "950.00", C.RENT_COLD)
        _booked(world, date(2027, month, 27), "3100.00", C.HH_SALARY, on=private)
        _booked(world, date(2027, month, 1), "-1100.00", C.HH_RENT, on=private)
        _booked(world, date(2027, month, 9), "-400.00", C.HH_GROCERIES, on=private)
    _booked(world, date(2027, 4, 1), "-1100.00", C.HH_RENT, on=private)
    _booked(world, date(2027, 4, 6), "-150.00", C.HH_GROCERIES, on=private)
    levers = HouseholdLevers(
        budget_targets=BudgetTargets(needs_max=Decimal("50.0"), wants_max=Decimal("30.0"))
    )
    world.cmd(
        household_scenarios.create_scenario,
        HouseholdScenarioCreate(name="Basis", is_default=True, levers=levers),
    )
    view = world.query(household_budget, TODAY)
    assert view.running is not None and view.running.free is not None
    fc = view.running.forecast
    assert fc is not None
    sources = {s.category: s for s in fc.sources}
    salary, flat = sources[C.HH_SALARY], sources[None]
    assert (salary.actual, salary.basis.value, salary.amount) == (
        Decimal("0.00"),
        "usual",
        Decimal("3100.00"),
    )
    assert (flat.arrived, flat.amount, flat.principal) == (
        False,
        Decimal("950.00"),
        Decimal("0.00"),
    )
    groups = {g.group.value: g for g in fc.groups}
    assert (groups["housing"].basis.value, groups["housing"].amount) == (
        "actual",
        Decimal("1100.00"),
    )
    assert (groups["groceries"].actual, groups["groceries"].amount) == (
        Decimal("150.00"),
        Decimal("400.00"),
    )
    assert fc.income == Decimal("4050.00") and fc.spending == Decimal("1500.00")
    assert fc.free == Decimal("2550.00")
    assert view.running.free < 0  # the month so far, which the forecast stands in for
    march = world.query(household_budget, TODAY, None, "2027-03")
    assert march.running is None or march.running.forecast is None


def test_a_forecast_that_cannot_be_read_leaves_the_budget_standing(world, monkeypatch, caplog):
    """D319: when the forecast's own checks refuse a month (its income codes or one-offs not
    adding up to the household month's), GET /household-budget still answers, the running
    month as so far without a forecast, and the refusal is logged without an amount."""
    import hausbuch.services.budget as service

    private = _private(world)
    for month in (1, 2, 3):  # the books of test_the_running_month_forecast
        _booked(world, date(2027, month, 3), "950.00", C.RENT_COLD)
        _booked(world, date(2027, month, 27), "3100.00", C.HH_SALARY, on=private)
        _booked(world, date(2027, month, 1), "-1100.00", C.HH_RENT, on=private)
        _booked(world, date(2027, month, 9), "-400.00", C.HH_GROCERIES, on=private)
    _booked(world, date(2027, 4, 1), "-1100.00", C.HH_RENT, on=private)
    world.cmd(
        household_scenarios.create_scenario,
        HouseholdScenarioCreate(
            name="Basis",
            is_default=True,
            levers=HouseholdLevers(
                budget_targets=BudgetTargets(needs_max=Decimal("50.0"), wants_max=Decimal("30.0"))
            ),
        ),
    )

    def refused(*_args, **_kwargs):
        raise ValueError("2027-04: the income codes do not add up to its private income")

    monkeypatch.setattr(service, "forecast", refused)
    with caplog.at_level("WARNING", logger="hausbuch.services.budget"):
        view = world.query(household_budget, TODAY)
    assert view.running is not None and view.running.estimate is not None
    assert view.running.forecast is None
    assert any("forecast" in r.getMessage() for r in caplog.records)


def test_a_past_month_and_the_panels_figures(world):
    """Phase 10 §7.14, mockup 33a v12: GET /household-budget?month= serves a closed month
    against the closed run before it (frames 3, 4), each line's codes by spending group
    (frame 14), the month's Notwendiges and Wünsche by group against those means (frames 13,
    15) and where Sparen went on average (frame 15b), every figure by the server (D269)."""
    from db.test_services_private_matching import PRIVATE_IBAN
    from db.test_services_transfers import SAVINGS_IBAN, _match, _savings

    private = _private(world)
    savings = _savings(world)
    with workspace_transaction(world.engine, world.ws) as conn:
        conn.execute(
            update(import_table)
            .where(import_table.c.id.in_([savings.import_id, private.import_id, world.import_id]))
            .values(
                first_booking_on=date(2026, 1, 1),
                last_booking_on=date(2027, 4, 30),
                created_at=datetime(2027, 5, 2, 8, 0, tzinfo=UTC),  # imported after April
            )
        )
    for month in (1, 2, 3, 4):
        _booked(world, date(2027, month, 3), "950.00", C.RENT_COLD)
        _booked(world, date(2027, month, 27), "3100.00", C.HH_SALARY, on=private)
        _booked(world, date(2027, month, 1), "-1100.00", C.HH_RENT, on=private)
        _booked(world, date(2027, month, 9), "-400.00", C.HH_GROCERIES, on=private)
        _booked(world, date(2027, month, 12), "-60.00", C.HH_RESTAURANT, on=private)
    for month, amount in ((1, "300.00"), (3, "450.00")):
        out = private.line(date(2027, month, 5), f"-{amount}", iban=SAVINGS_IBAN, purpose="Sparen")
        into = savings.line(date(2027, month, 5), amount, iban=PRIVATE_IBAN, purpose="Sparen")
        for tx in (out, into):
            _match(world, tx)
    levers = HouseholdLevers(
        budget_targets=BudgetTargets(needs_max=Decimal("50.0"), wants_max=Decimal("30.0"))
    )
    world.cmd(
        household_scenarios.create_scenario,
        HouseholdScenarioCreate(name="Basis", is_default=True, levers=levers),
    )
    today = date(2027, 5, 10)  # January to April closed, May running
    now = world.query(household_budget, today)
    assert now == world.query(household_budget, today, None, "2027-05")
    assert now.window.months == ["2027-01", "2027-02", "2027-03", "2027-04"]
    assert now.running is not None and now.running.free is not None

    april = world.query(household_budget, today, None, "2027-04")
    assert april.window.months == ["2027-01", "2027-02", "2027-03"]  # the run before April
    assert april.running is not None and april.running.month == "2027-04"
    assert april.running.free is None and april.running.estimate is None  # not running today
    assert (april.running.need, april.running.want) == (Decimal("1500.00"), Decimal("60.00"))
    assert april.running.need_budget is not None and april.running.need_left is not None

    # frame 14: the line's codes by group, summing to the line
    need = next(li for li in april.lines if li.key is L.NEED)
    assert need.group_means is not None
    assert sum(g.monthly for g in need.group_means) == need.monthly
    assert all(g.share is not None for g in need.group_means)
    saving = next(li for li in april.lines if li.key is L.SAVING)
    assert saving.group_means is None

    # frames 13, 15: April by group against the window's group means
    groups = april.running.month_groups
    assert groups is not None
    assert sum(g.amount for g in groups if g.key is L.NEED) == april.running.need
    assert sum(g.amount for g in groups if g.key is L.WANT) == april.running.want
    means = {(li.key, g.group): g.monthly for li in april.lines for g in li.group_means or []}
    for row in groups:
        assert row.mean == means.get((row.key, row.group), Decimal("0.00"))
        assert row.difference == row.amount - row.mean

    # frame 15b: the transfers to the Tagesgeld over January to March, ÷ 3
    assert april.saving_destinations is not None and len(april.saving_destinations) == 1
    tagesgeld = april.saving_destinations[0]
    assert tagesgeld.account_id == savings.account_id
    assert tagesgeld.total == Decimal("750.00") and tagesgeld.monthly == Decimal("250.00")
    assert april.saving_rest == saving.monthly - Decimal("250.00")


def test_a_month_outside_the_range_is_refused(world):
    from hausbuch.services.errors import RuleViolationError

    for month in ("2025-12", "2027-05"):
        with pytest.raises(RuleViolationError):
            world.query(household_budget, TODAY, None, month)

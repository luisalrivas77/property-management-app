"""Phase 10 §7.15, D320–D326, on the database: GET /household-budget/fixed's reads
(services.fixed_budget), the save, „Nicht jetzt“, „Als Budget übernehmen“ in Durchspielen, an
ordinary scenario save carrying the budget, and the reads that follow a saved budget (the
goal's Anlegbar, the running month). The arithmetic is tests/fixtures/phase10/budget_*.yaml
(tests/rules/test_phase10_budget_proposal.py). The world is test_plan_inputs._projected with
its groceries (rows INVENTED, round values): salary 500 € a month, a restaurant of 300 € and a
market of 100 € every month (both fixed payments, D300), and a bakery of 20, 40 and 30 € at
three bakeries (variable, mean 30 €); the newest closed month March 2027, today 10 April 2027;
a goal of 100,000 € by December 2028, on track."""

from datetime import date
from decimal import Decimal

import pytest
from db.matching_support import World
from db.test_goal_path import DOABLE, _created_events, _goal_world, _save
from db.test_goal_tracking import _follow, _series
from db.test_household_goal import _goal
from db.test_plan_inputs import _counted, _projected
from db.test_services_health import _book
from db.test_services_health_snapshots import NOW, TODAY

from hausbuch.rules.errors import HOUSEHOLD_SCENARIO_BUDGET_INVALID
from hausbuch.rules.plan import projection as N_SPREAD
from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.api import BudgetCollision, InboxItemKind
from hausbuch.schemas.budget import BudgetJudgementWord, BudgetTriggerKind
from hausbuch.schemas.goal import GoalWord
from hausbuch.schemas.health import HealthTodoCode
from hausbuch.schemas.plan import (
    BudgetResolution,
    FixedBudgetDismiss,
    FixedBudgetSave,
    GoalPathAdopt,
    HouseholdScenarioCreate,
    SpendingChange,
)
from hausbuch.services import budget, health, household_scenarios, plan, plan_inputs, review
from hausbuch.services import fixed_budget as service
from hausbuch.services import goal as goal_service
from hausbuch.services.errors import BudgetCollisionError, RuleViolationError

pytestmark = pytest.mark.db

EUR = Decimal
BAKERIES = ((1, "-20.00", "Bäcker A"), (2, "-40.00", "Bäcker B"), (3, "-30.00", "Bäcker C"))


@pytest.fixture
def world(app_engine, fresh_workspaces) -> World:
    w = World(app_engine, fresh_workspaces[0], now=NOW)
    _, private = _projected(w, groceries=True)
    for month, amount, name in BAKERIES:
        _book(w, private.line(date(2027, month, 12), amount, name=name), amount, C.HH_BAKERY)
    _series(w)
    _follow(w, None, goal=_goal("100000.00"))
    return w


@pytest.fixture(autouse=True)
def _above_target_at_once(monkeypatch):
    """Phase 10 §7.25 (b), D363: these figures were worked for the walk that invests the money
    above the reserve target in the first month (D301 (a) 3); the default is now 12 months, so
    the file runs with the at-once spread (the lever's value 1), which D363 keeps."""
    monkeypatch.setattr(N_SPREAD, "ABOVE_TARGET_MONTHS", 1)


def _read(world: World, month: str | None = None):
    return world.query(service.fixed_budget, TODAY, None, month)


def _refused(call) -> None:
    with pytest.raises(RuleViolationError) as refused:
        call()
    assert list(refused.value.codes) == [HOUSEHOLD_SCENARIO_BUDGET_INVALID]


def _save_budget(world: World, **amounts: str):
    return world.cmd(
        service.save_budget, FixedBudgetSave(amounts={C(k): EUR(v) for k, v in amounts.items()})
    )


def test_the_proposal_without_a_saved_budget(world):
    got = _read(world)
    assert got.saved is None and got.identity is None and got.judgement is None
    assert got.todos == [] and got.triggers == []
    p = got.proposal
    assert p is not None and got.income == p.income == EUR("500.00")
    # the restaurant and the market are fixed payments: their monthly amount, never cut (D322)
    assert sorted((f.category, f.monthly) for f in p.fixed) == [
        (C.HH_GROCERIES, EUR("100.00")),
        (C.HH_RESTAURANT, EUR("300.00")),
    ]
    amounts = {c.key: c.amount for c in p.categories}
    assert amounts[C.HH_GROCERIES] == EUR("30.00")  # the bakeries' mean, the variable part
    assert amounts[C.HH_DINING] == EUR("0.00")  # all of it the restaurant's fixed payment
    assert (p.total, p.saving) == (EUR("430.00"), EUR("70.00"))
    # on track: the goal needs the measured saving, nothing to cut
    assert (p.goal_need, p.missing) == (EUR("70.00"), EUR("0.00"))
    assert (got.proposal_identity.month, got.proposal_identity.saving) == ("2027-04", p.saving)


def test_save_supersedes_the_default_with_the_servers_figures(world):
    before = world.query(household_scenarios.default_scenario)
    row = _save_budget(world, hh_groceries="30.00", hh_dining="0.00")
    assert row.supersedes_id == before.id and row.is_default
    assert _created_events(world, row.id) == 1
    saved = row.levers.budget
    assert saved.from_month == "2027-04"
    assert sorted(f.category for f in saved.fixed) == [C.HH_GROCERIES, C.HH_RESTAURANT]
    assert (saved.income_at_save, saved.saving_at_save) == (EUR("500.00"), EUR("70.00"))
    got = _read(world)
    assert (got.saved.total, got.identity.saving) == (EUR("430.00"), EUR("70.00"))
    assert got.todos == [] and got.triggers == []
    # the month running today, category by category: nothing booked in April yet
    judged = {j.key: j for j in got.judgement}
    assert judged[C.HH_GROCERIES].budget == EUR("130.00")  # 30 + the market's 100
    assert judged[C.HH_DINING].budget == EUR("300.00")  # the restaurant
    assert all(j.word is BudgetJudgementWord.ON_OR_UNDER for j in judged.values())


def test_budget_pruefen_and_nicht_jetzt(world):
    assert world.query(service.budget_inbox_items, TODAY) == []  # no saved budget
    _save_budget(world, hh_groceries="60.00")  # Σ 460, saving 40, below the goal's 70
    got = _read(world)
    assert [t.kind for t in got.triggers] == [BudgetTriggerKind.GOAL_NEEDS_MORE]
    assert [t.code for t in got.todos] == [HealthTodoCode.BUDGET_CHECK]
    # Zu prüfen lists it too (§7.15 (f))
    (card,) = world.query(service.budget_inbox_items, TODAY)
    assert card.kind is InboxItemKind.BUDGET_CHECK and card.question == "Budget prüfen"
    _refused(lambda: world.cmd(service.dismiss_check, FixedBudgetDismiss(fingerprint="x" * 32)))
    row = world.cmd(service.dismiss_check, FixedBudgetDismiss(fingerprint=got.fingerprint))
    assert row.levers.budget.dismissed == got.fingerprint
    again = _read(world)
    assert again.todos == [] and again.fingerprint == got.fingerprint
    assert world.query(service.budget_inbox_items, TODAY) == []
    same = world.cmd(service.dismiss_check, FixedBudgetDismiss(fingerprint=got.fingerprint))
    assert same.id == row.id  # dismissing again writes nothing


def test_the_budget_card_is_its_own_read_and_shares_the_routes_view(world):
    """Phase 10 §7.23 (d) (D353): GET /inbox no longer computes the fixed budget; the card is
    GET /inbox/budget's, built from the view GET /household-budget/fixed keeps, so the second
    of the two reads computes nothing again."""
    _save_budget(world, hh_groceries="60.00")
    plan_inputs.clear()
    with plan_inputs.bypass():
        uncached = world.query(service.budget_inbox_items, TODAY)
    assert [c.kind for c in uncached] == [InboxItemKind.BUDGET_CHECK]
    assert not [
        i for i in world.query(review.inbox, today=TODAY) if i.kind is InboxItemKind.BUDGET_CHECK
    ]
    view = world.query(service.fixed_budget, TODAY)
    with _counted(world) as card:
        assert world.query(service.budget_inbox_items, TODAY) == uncached
    assert card[0] <= 6, card[0]  # the scenario, the stamp: no budget computed again
    assert world.query(service.fixed_budget, TODAY) == view


def test_the_sides_the_screens_compare(world):
    """§7.15 (g) screens, read only: each budget by class, the differences and the lines, so
    no screen adds euros."""
    sides = _read(world).sides
    assert sides is not None and sides.saved is None and sides.proposal_less_saved is None
    p = sides.proposal
    # groceries 30 + the market's 100 are needs; the restaurant's 300 a want (fixed payments)
    assert (p.need, p.want, p.need_fixed, p.want_fixed) == (
        EUR("130.00"),
        EUR("300.00"),
        EUR("100.00"),
        EUR("300.00"),
    )
    assert (p.total, p.saving) == (EUR("430.00"), EUR("70.00"))
    # on track: the proposal is the usual month, nothing cut
    assert sides.usual == p
    assert all(v == 0 for v in sides.proposal_less_usual.model_dump().values())
    lines = {(c.key, c.fixed_key is not None): c for c in sides.proposal_changes}
    assert lines[(C.HH_GROCERIES, False)].after == EUR("30.00")
    assert lines[(C.HH_RESTAURANT, True)].label is not None
    assert all(c.difference == 0 for c in sides.proposal_changes)
    assert sides.saved_changes == []

    _save_budget(world, hh_groceries="60.00")  # Σ 460, saving 40, below the goal's 70
    got = _read(world)
    sides = got.sides
    assert sides.saved.total == EUR("460.00") and sides.saved.saving == EUR("40.00")
    assert sides.proposal_less_saved.total == EUR("-30.00")
    assert sides.proposal_less_saved.saving == EUR("30.00")
    (change,) = [c for c in sides.saved_changes if c.fixed_key is None]
    assert (change.key, change.before, change.after, change.difference) == (
        C.HH_GROCERIES,
        EUR("60.00"),
        EUR("30.00"),
        EUR("-30.00"),
    )
    (trigger,) = got.triggers
    assert trigger.difference == trigger.now - trigger.saved


def test_a_fixed_want_cancelled_whole_and_a_fixed_need_never(world):
    """D322 amended 3 Dec 2026: the save body names the fixed wants the budget cancels."""
    fixed = {f.category: f.key for f in _read(world).proposal.fixed}
    restaurant, market = fixed[C.HH_RESTAURANT], fixed[C.HH_GROCERIES]
    _refused(
        lambda: world.cmd(
            service.save_budget,
            FixedBudgetSave(amounts={C.HH_GROCERIES: EUR("30")}, cancelled=[market]),
        )
    )
    row = world.cmd(
        service.save_budget,
        FixedBudgetSave(amounts={C.HH_GROCERIES: EUR("30")}, cancelled=[restaurant]),
    )
    saved = row.levers.budget
    assert [(f.category, f.cancelled) for f in sorted(saved.fixed, key=lambda f: f.category)] == [
        (C.HH_GROCERIES, False),
        (C.HH_RESTAURANT, True),
    ]
    assert (saved.total, saved.saving_at_save) == (EUR("130.00"), EUR("370.00"))
    got = _read(world)
    assert got.identity.saving == EUR("370.00")
    judged = {j.key: j.budget for j in got.judgement}
    # the cancelled restaurant counts 0: dining has no budget and nothing booked, no row
    assert C.HH_DINING not in judged and judged[C.HH_GROCERIES] == EUR("130.00")


def test_save_refuses_a_code_that_is_not_a_category_and_a_past_month(world):
    _refused(lambda: _save_budget(world, hh_bakery="20.00"))  # Lebensmittel is hh_groceries
    _refused(
        lambda: world.cmd(
            service.save_budget,
            FixedBudgetSave(amounts={C.HH_GROCERIES: EUR("30")}, from_month="2027-03"),
        )
    )
    _refused(lambda: world.cmd(service.dismiss_check, FixedBudgetDismiss(fingerprint="x")))


def test_an_ordinary_save_carries_the_budget_and_refuses_another(world):
    saved = _save_budget(world, hh_groceries="30.00").levers.budget
    current = world.query(household_scenarios.default_scenario)
    body = current.levers.model_dump(mode="json")
    body.pop("budget")
    row = world.cmd(
        household_scenarios.create_scenario,
        HouseholdScenarioCreate(
            name="Basis", is_default=True, supersedes_id=current.id, levers=body
        ),
    )
    assert row.levers.budget == saved  # a body without the budget keeps it
    altered = saved.model_copy(update={"amounts": {C.HH_GROCERIES: EUR("1.00")}})
    _refused(lambda: _save(world, budget=altered))


def test_the_key_figures_and_the_stored_months_do_not_follow_the_budget(world):
    """§7.15 (b): only the walk, the ceiling, tracking and Anlegbar read a saved budget; GET
    /health's key figures, the stored health snapshots and the plan's measured surplus stay."""
    health_before = world.query(health.health, TODAY)
    months_before = world.query(health.health_months, "2027-01", "2027-03", TODAY)
    surplus_before = world.query(plan.household_plan, TODAY).surplus
    _save_budget(world, hh_groceries="10.00")
    assert world.query(health.health, TODAY) == health_before
    assert world.query(health.health_months, "2027-01", "2027-03", TODAY) == months_before
    assert world.query(plan.household_plan, TODAY).surplus == surplus_before


def test_the_goal_and_the_running_month_read_the_saved_budget(world):
    before = world.query(goal_service.goal, TODAY).goal_path
    _save_budget(world, hh_groceries="10.00")  # Σ 410 instead of the measured 430
    after = world.query(goal_service.goal, TODAY).goal_path
    # Review 3 Dec 2026 (Luis: „the goal triggers the calculation of the budget“): the plan's
    # Anlegbar reads the real months, never the saved budget (was 18 more: the budget's 20
    # less spending after the 10 % buffer); the word reads the budget's walk
    assert after.anlegbar == before.anlegbar
    view = world.query(budget.household_budget, TODAY)
    assert view.running is not None and view.running.budget == EUR("410.00")
    assert view.running.need_budget == EUR("110.00")  # the market's 100 + 10


def test_als_budget_uebernehmen_folds_lasting_changes(world):
    _refused(lambda: world.cmd(service.adopt_changes))
    lasting = SpendingChange(code=C.HH_BAKERY, monthly=EUR("10.00"), from_month="2027-04")
    trip = SpendingChange(
        code=C.HH_RESTAURANT, monthly=EUR("100.00"), from_month="2027-04", to_month="2027-06"
    )
    _save(world, spending_changes=[lasting, trip])
    row = world.cmd(service.adopt_changes)
    assert row.levers.budget.amounts[C.HH_GROCERIES] == EUR("10.00")  # 30 + (10 − 30)
    assert [c.code for c in row.levers.spending_changes] == [C.HH_RESTAURANT]  # a what-if


LASTING = SpendingChange(code=C.HH_BAKERY, monthly=EUR("10.00"), from_month="2027-04")


def _saved(world: World, amounts, **body):
    return world.cmd(
        service.save_budget,
        FixedBudgetSave(amounts={C(k): EUR(v) for k, v in amounts.items()}, **body),
    )


def test_a_change_on_a_budget_line_collides_and_the_save_asks(world):
    """3 Dec 2026 (Luis: keep what differs, ask on a collision): the bakery's lasting 10 € is
    a change on groceries, a line the budget holds. As whole months: the save's 30 + the
    market's 100 = 130 against the usual 30 + the market's 100 + (10 − 30) = 110, so the save
    is refused with both; a change on clothing (no line, no spending) stays."""
    clothing = SpendingChange(code=C.HH_CLOTHING, monthly=EUR("50.00"), from_month="2027-04")
    _save(world, spending_changes=[LASTING, clothing])
    with pytest.raises(BudgetCollisionError) as refused:
        _saved(world, {"hh_groceries": "30.00"})
    assert refused.value.codes == ("household_scenario.budget_collision",)
    assert refused.value.collisions == (
        BudgetCollision(key=C.HH_GROCERIES, budget=EUR("130.00"), change=EUR("110.00")),
    )
    kept = _saved(
        world, {"hh_groceries": "30.00"}, resolutions={C.HH_GROCERIES: BudgetResolution.BUDGET}
    )
    assert kept.levers.budget.amounts == {C.HH_GROCERIES: EUR("30.00")}
    assert [c.code for c in kept.levers.spending_changes] == [C.HH_CLOTHING]
    # the clothing change applies as before: 50 on a code without spending, on the budget
    first = world.query(plan.household_plan, TODAY).months[0]
    assert first.spending_delta == EUR("50.00")


def test_the_change_kept_becomes_the_line(world):
    _save(world, spending_changes=[LASTING])
    row = _saved(
        world, {"hh_groceries": "30.00"}, resolutions={C.HH_GROCERIES: BudgetResolution.CHANGE}
    )
    assert row.levers.budget.amounts == {C.HH_GROCERIES: EUR("10.00")}
    assert row.levers.spending_changes == []


def test_an_equal_change_is_dropped_silently(world):
    _save(world, spending_changes=[LASTING])
    row = _saved(world, {"hh_groceries": "10.00"})  # 10 + the market's 100 = 110, as planned
    assert row.levers.spending_changes == []


def test_a_budget_from_a_later_month_keeps_the_months_before(world):
    """The change's months before the budget's first one stay (the walk is on the mean then)."""
    _save(world, spending_changes=[LASTING])
    row = _saved(
        world,
        {"hh_groceries": "30.00"},
        from_month="2027-06",
        resolutions={C.HH_GROCERIES: BudgetResolution.BUDGET},
    )
    assert [(c.code, c.monthly, c.from_month, c.to_month) for c in row.levers.spending_changes] == [
        (C.HH_BAKERY, EUR("10.00"), "2027-04", "2027-05")
    ]
    months = {m.month: m.spending_delta for m in world.query(plan.household_plan, TODAY).months}
    assert (months["2027-05"], months["2027-06"]) == (EUR("-20.00"), EUR("0.00"))


def test_the_walk_never_spends_a_change_on_top_of_a_line(world):
    """A change on a line that reaches the levers after the save (an ordinary scenario save
    carries the budget) is cut by the guard: the plan and the goal walk the line only."""
    _save_budget(world, hh_groceries="30.00")
    before = world.query(goal_service.goal, TODAY).goal_path
    _save(world, spending_changes=[LASTING])
    assert world.query(plan.household_plan, TODAY).months[0].spending_delta == EUR("0.00")
    assert world.query(goal_service.goal, TODAY).goal_path.anlegbar == before.anlegbar


def test_a_path_adopted_the_old_way_stays_a_what_if_beside_a_budget(app_engine, fresh_workspaces):
    """test_goal_path's world (no groceries). A path adopted before 3 Dec 2026 wrote its wants
    cut as a spending change: the restaurant (a fixed want of 300 €) at 0 to the goal's year.
    It has an end month, so it never collides with a budget (review 3 Dec 2026, F8: only a
    lasting change does): a budget that keeps the restaurant is saved, the change stays a
    what-if the walk's guard mutes on the dining line. Until then the save was refused
    (dining 300 against 0) unless the budget cancelled the restaurant."""
    w = World(app_engine, fresh_workspaces[0], now=NOW)
    _goal_world(w)
    cut = SpendingChange(
        code=C.HH_RESTAURANT, monthly=EUR("0.00"), from_month="2027-05", to_month="2028-12"
    )
    _save(w, spending_changes=[cut])
    proposal = _read(w).proposal
    assert (proposal.total, proposal.saving) == (EUR("0.00"), EUR("500.00"))
    assert (proposal.goal_need, proposal.missing) == (EUR("280.01"), EUR("0.00"))
    assert [f.cancelled for f in proposal.fixed] == [True]
    amounts = {c.key: c.amount for c in proposal.categories}
    row = w.cmd(service.save_budget, FixedBudgetSave(amounts=amounts))
    assert [c.code for c in row.levers.spending_changes] == [C.HH_RESTAURANT]
    assert row.levers.budget.total == EUR("300.00")


# --- Review 3 Dec 2026: one path, the goal's budget is the proposal on the real months ----------


def _clothing(w: World, private) -> None:
    """Clothing 20.00 € in January and 11.80 € in March 2027 (a variable want, mean 10.60; not
    every month, so never a fixed payment, D300)."""
    for month, amount, name in ((1, "-20.00", "Laden A"), (3, "-11.80", "Laden B")):
        line = private.line(date(2027, month, 20), amount, name=name)
        _book(w, line, amount, C.HH_CLOTHING)


def _goal_world_with_clothing(app_engine, fresh_workspaces) -> World:
    """test_goal_path's world (income 500, the restaurant a fixed want of 300 €, the goal
    320,000 € needing the restaurant cancelled) with clothing 10.60 a month."""
    w = World(app_engine, fresh_workspaces[0], now=NOW)
    _, private = _projected(w)
    _clothing(w, private)
    _series(w)
    _follow(w, None, goal=_goal(DOABLE))
    return w


def test_als_budget_uebernehmen_on_a_saved_budget_keeps_the_change_and_the_cancels(
    app_engine, fresh_workspaces
):
    """F1: saved clothing 6 (mean 10.60), groceries 30, the restaurant cancelled; a lasting
    change „clothing 8“ taken into the budget is the line's new amount, 8 (never the saved 6 +
    (8 − 10.60) = 3.40), and the restaurant stays cancelled."""
    w = World(app_engine, fresh_workspaces[0], now=NOW)
    _, private = _projected(w, groceries=True)
    for month, amount, name in BAKERIES:
        _book(w, private.line(date(2027, month, 12), amount, name=name), amount, C.HH_BAKERY)
    _clothing(w, private)
    _series(w)
    _follow(w, None, goal=_goal("100000.00"))
    restaurant = next(f.key for f in _read(w).proposal.fixed if f.category is C.HH_RESTAURANT)
    _saved(w, {"hh_groceries": "30.00", "hh_clothing": "6.00"}, cancelled=[restaurant])
    change = SpendingChange(code=C.HH_CLOTHING, monthly=EUR("8.00"), from_month="2027-04")
    _save(w, spending_changes=[change])
    row = w.cmd(service.adopt_changes)
    saved = row.levers.budget
    assert saved.amounts[C.HH_CLOTHING] == EUR("8.00")
    assert saved.amounts[C.HH_GROCERIES] == EUR("30.00")
    assert [f.key for f in saved.fixed if f.cancelled] == [restaurant]
    assert row.levers.spending_changes == []


def test_adopting_writes_the_proposal_and_budget_pruefen_stays_quiet(app_engine, fresh_workspaces):
    """F3 (D326): the goal's plan adopted writes exactly the budget's proposal for the goal's
    need (whole euros on the real months), so right after adopting the saving meets the need
    and „Budget prüfen“ raises nothing."""
    w = _goal_world_with_clothing(app_engine, fresh_workspaces)
    proposal = _read(w).proposal
    assert proposal.goal_need is not None and proposal.missing == EUR("0.00")
    row = w.cmd(goal_service.adopt_path)
    saved = row.levers.budget
    assert saved.amounts == {
        c.key: c.amount for c in proposal.categories if c.amount > 0 or c.usual > 0
    }
    assert [f.key for f in saved.fixed if f.cancelled] == [
        f.key for f in proposal.fixed if f.cancelled
    ]
    got = _read(w)
    assert got.triggers == [] and got.todos == []
    assert got.identity.saving >= got.proposal.goal_need


def test_adopting_after_an_own_budget_writes_the_proposal_and_asks_on_lasting_changes(
    app_engine, fresh_workspaces
):
    """F2 replaced (Luis, 3 Dec 2026: the goal triggers the budget; your own budget is the
    what-if path): a budget saved by the household is never the base of the goal's cut.
    Adopting writes the proposal from the real months; a lasting change of the household on a
    line (clothing 8) is asked about, a temporary one (the restaurant to June) is not and
    stays."""
    w = _goal_world_with_clothing(app_engine, fresh_workspaces)
    proposal = _read(w).proposal
    _saved(w, {"hh_clothing": "3.00"})  # the household's own budget, the restaurant kept
    lasting = SpendingChange(code=C.HH_CLOTHING, monthly=EUR("8.00"), from_month="2027-04")
    trip = SpendingChange(
        code=C.HH_RESTAURANT, monthly=EUR("100.00"), from_month="2027-04", to_month="2027-06"
    )
    _save(w, spending_changes=[lasting, trip])
    clothing = next(c.amount for c in proposal.categories if c.key is C.HH_CLOTHING)
    with pytest.raises(BudgetCollisionError) as refused:
        w.cmd(goal_service.adopt_path)
    assert refused.value.collisions == (
        BudgetCollision(key=C.HH_CLOTHING, budget=clothing, change=EUR("8.00")),
    )
    row = w.cmd(
        goal_service.adopt_path,
        GoalPathAdopt(resolutions={C.HH_CLOTHING: BudgetResolution.BUDGET}),
    )
    saved = row.levers.budget
    assert saved.amounts == {
        c.key: c.amount for c in proposal.categories if c.amount > 0 or c.usual > 0
    }
    assert [c.code for c in row.levers.spending_changes] == [C.HH_RESTAURANT]
    got = _read(w)  # the saving after the resolution still meets the goal's need
    assert got.triggers == [] and got.identity.saving >= got.proposal.goal_need


# --- Second review, 3 Dec 2026 ------------------------------------------------------------------


def _cafe_world(app_engine, fresh_workspaces) -> World:
    """test_goal_path's world (income 500, the restaurant a fixed want of 300 €, the goal
    320,000 €) with a café of 30, 50 and 40 € (a variable want on the dining line, mean 40)."""
    w = World(app_engine, fresh_workspaces[0], now=NOW)
    _, private = _projected(w)
    for month, amount, name in ((1, "-30.00", "Cafe A"), (2, "-50.00", "Cafe B")) + (
        (3, "-40.00", "Cafe C"),
    ):
        _book(w, private.line(date(2027, month, 14), amount, name=name), amount, C.HH_CAFE)
    _series(w)
    _follow(w, None, goal=_goal(DOABLE))
    return w


CAFE_30 = SpendingChange(code=C.HH_CAFE, monthly=EUR("30.00"), from_month="2027-04")


def _restaurant(w: World):
    return next(f.key for f in _read(w).proposal.fixed if f.category is C.HH_RESTAURANT)


def test_a_kept_change_never_brings_a_cancelled_subscription_back(app_engine, fresh_workspaces):
    """A: dining 20 with the restaurant (300) cancelled; „café 30“ (mean 40) taken into the
    budget makes dining 30 and the saving 470 (was dining 330, saving 170: the cancelled
    restaurant counted in the implied month, subtracted only as kept)."""
    w = _cafe_world(app_engine, fresh_workspaces)
    restaurant = _restaurant(w)
    _saved(w, {"hh_dining": "20.00"}, cancelled=[restaurant])
    _save(w, spending_changes=[CAFE_30])
    row = w.cmd(service.adopt_changes)
    saved = row.levers.budget
    assert saved.amounts[C.HH_DINING] == EUR("30.00")
    assert [f.key for f in saved.fixed if f.cancelled] == [restaurant]
    assert saved.saving_at_save == EUR("470.00")


def test_a_change_on_the_cancelled_subscriptions_own_code_is_its_line(app_engine, fresh_workspaces):
    """A: „restaurant 100“ with the restaurant cancelled: the line's variable amount is 100,
    the subscription stays cancelled."""
    w = _cafe_world(app_engine, fresh_workspaces)
    restaurant = _restaurant(w)
    _saved(w, {"hh_dining": "20.00"}, cancelled=[restaurant])
    lasting = SpendingChange(code=C.HH_RESTAURANT, monthly=EUR("100.00"), from_month="2027-04")
    _save(w, spending_changes=[CAFE_30, lasting])
    row = w.cmd(service.adopt_changes)
    saved = row.levers.budget
    assert saved.amounts[C.HH_DINING] == EUR("130.00")  # café 30 + restaurant 100
    assert [f.key for f in saved.fixed if f.cancelled] == [restaurant]


def test_the_goal_adopt_keeping_the_cafe_change_keeps_the_cancel(app_engine, fresh_workspaces):
    """A through the goal's adopt: the proposal cancels the restaurant; „café 30“ kept
    („change“) makes dining 30, the restaurant still cancelled, the saving 470."""
    w = _cafe_world(app_engine, fresh_workspaces)
    restaurant = _restaurant(w)
    _save(w, spending_changes=[CAFE_30])
    with pytest.raises(BudgetCollisionError):
        w.cmd(goal_service.adopt_path)
    row = w.cmd(
        goal_service.adopt_path,
        GoalPathAdopt(resolutions={C.HH_DINING: BudgetResolution.CHANGE}),
    )
    saved = row.levers.budget
    assert saved.amounts[C.HH_DINING] == EUR("30.00")
    assert [f.key for f in saved.fixed if f.cancelled] == [restaurant]
    assert saved.saving_at_save == EUR("470.00")
    assert row.levers.spending_changes == []


def test_a_kept_change_that_breaks_the_plan_is_refused(app_engine, fresh_workspaces):
    """B: a lasting clothing change above what the plan leaves room for, kept („change“),
    would save less than the goal's need: refused, naming the change; nothing written."""
    w = _goal_world_with_clothing(app_engine, fresh_workspaces)
    proposal = _read(w).proposal
    clothing = next(c.amount for c in proposal.categories if c.key is C.HH_CLOTHING)
    breach = clothing + (proposal.saving - proposal.goal_need) + EUR("5.00")
    _save(
        w,
        spending_changes=[SpendingChange(code=C.HH_CLOTHING, monthly=breach, from_month="2027-04")],
    )
    before = w.query(household_scenarios.default_scenario)
    with pytest.raises(RuleViolationError) as refused:
        w.cmd(
            goal_service.adopt_path,
            GoalPathAdopt(resolutions={C.HH_CLOTHING: BudgetResolution.CHANGE}),
        )
    assert list(refused.value.codes) == [HOUSEHOLD_SCENARIO_BUDGET_INVALID]
    assert "hh_clothing" in str(refused.value)
    assert w.query(household_scenarios.default_scenario).id == before.id


def test_an_own_budget_short_of_the_goal_is_replaced_by_the_proposal(app_engine, fresh_workspaces):
    """D (Luis: „the goal triggers the budget“): on the real months the goal is on track, but
    the household's own budget (clothing 60 against a usual 11) leaves it short; adopting
    writes the proposal from the real months (no cut needed: the usual months) and the word
    reads on track again."""
    w = _goal_world_with_clothing(app_engine, fresh_workspaces)
    reached = w.query(goal_service.goal, TODAY).projected
    _save(w, goal=_goal(str((reached - EUR("300")).quantize(EUR("1.00")))))
    assert w.query(goal_service.goal, TODAY).word is GoalWord.ON_TRACK
    proposal = _read(w).proposal
    _saved(w, {"hh_clothing": "60.00"})
    assert w.query(goal_service.goal, TODAY).word is not GoalWord.ON_TRACK
    row = w.cmd(goal_service.adopt_path)
    assert row.levers.budget.amounts == {
        c.key: c.amount for c in proposal.categories if c.amount > 0 or c.usual > 0
    }
    assert w.query(goal_service.goal, TODAY).word is GoalWord.ON_TRACK


def test_the_month_by_code_and_the_groups_judgement(app_engine, fresh_workspaces):
    """§7.50 1 (D648): the category panel's month. GET /household-budget's `month_codes` place
    the running month's spending as `month_groups` does (a payment marked one-off left out), so
    each group's codes add up to its amount; GET /household-budget/fixed's `judgement_groups`
    sum the judgement per class and group, and their `spent` is the group's amount. April 2027
    so far (INVENTED): the market 100 EUR, a bakery 25 EUR, the restaurant 300 EUR and a cake
    of 60 EUR at a bakery, marked one-off."""
    from hausbuch.schemas.budget import BudgetLineKey as L
    from hausbuch.schemas.household import HouseholdGroup
    from hausbuch.schemas.recurring import OneOffMarkRequest, SpendingMarkAnswer
    from hausbuch.services import spending_marks

    w = World(app_engine, fresh_workspaces[0], now=NOW)
    _, private = _projected(w, groceries=True)
    for month, amount, name in BAKERIES:
        _book(w, private.line(date(2027, month, 12), amount, name=name), amount, C.HH_BAKERY)
    _series(w)
    _follow(w, None, goal=_goal("100000.00"))
    _save_budget(w, hh_groceries="30.00", hh_dining="0.00")
    for day, amount, name, code in (
        (2, "-100.00", "Markt Muster", C.HH_GROCERIES),
        (3, "-25.00", "Bäcker A", C.HH_BAKERY),
        (4, "-300.00", "Trattoria Muster", C.HH_RESTAURANT),
    ):
        _book(w, private.line(date(2027, 4, day), amount, name=name), amount, code)
    line = private.line(date(2027, 4, 5), "-60.00", name="Bäcker Fest")
    (cake,) = _book(w, line, "-60.00", C.HH_BAKERY)
    w.cmd(
        spending_marks.record_one_off,
        OneOffMarkRequest(allocation_id=cake.id, answer=SpendingMarkAnswer.ONE_OFF),
        TODAY,
    )

    running = w.query(budget.household_budget, TODAY).running
    assert running is not None and running.month == "2027-04"
    assert running.month_groups is not None and running.month_codes is not None
    codes = {(c.key, c.category): c.amount for c in running.month_codes}
    # the cake's 60 EUR marked one-off is not in the bakery's code, as it is not in its group
    assert codes[(L.NEED, C.HH_BAKERY)] == EUR("25.00")
    assert codes[(L.NEED, C.HH_GROCERIES)] == EUR("100.00")
    groups = {(g.key, g.group): g.amount for g in running.month_groups}
    assert groups[(L.NEED, HouseholdGroup.GROCERIES)] == EUR("125.00")
    for (key, group), amount in groups.items():
        parts = [c.amount for c in running.month_codes if (c.key, c.group) == (key, group)]
        assert sum(parts, EUR("0.00")) == amount
    # each group's codes largest first
    grocery = [c.category for c in running.month_codes if c.group is HouseholdGroup.GROCERIES]
    assert grocery == [C.HH_GROCERIES, C.HH_BAKERY]

    fixed = _read(w)
    assert fixed.judgement_groups is not None
    judged = {(j.budget_class.value, j.group): j for j in fixed.judgement_groups}
    groceries = judged[("need", HouseholdGroup.GROCERIES)]
    assert (groceries.budget, groceries.spent) == (EUR("130.00"), EUR("125.00"))
    assert groceries.left == EUR("5.00")
    # the chips' spent is the head's amount, group by group
    for (key, group), amount in groups.items():
        row = judged.get((key.value, group))
        assert row is not None and row.spent == amount, (key, group)

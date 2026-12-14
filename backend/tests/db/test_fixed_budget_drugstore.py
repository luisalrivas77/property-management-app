"""Phase 10 §7.60 (D671, 14 Dec 2026), on the database: Drogerie leaves Lebensmittel for a group
of its own, so a budget saved before D671 holds one Lebensmittel line (hh_groceries) sized with
the drugstore's spending and no Drogerie line. Read and written on its own keys, that line still
stands for hh_drugstore (as D658's hh_subscriptions line stands for its former codes): the
drugstore is never counted a second time at its usual month beside it, Durchspielen's preview
and save keep it so, and „Budget prüfen“'s save moves the budget to today's keys. Whether a
budget is such a legacy one is read from the stored budget, never from a body alone: a budget
already on today's keys that a draft leaves the Drogerie line out of gets it back at its usual
month. The world is tests/db/test_fixed_budget.py's (rows INVENTED, round values) with a
drugstore of 20, 30 and 40 € (mean 30 €, variable)."""

from datetime import date
from decimal import Decimal

import pytest
from db.matching_support import World
from db.test_fixed_budget import (
    BAKERIES,
    _above_target_at_once,  # noqa: F401  (autouse fixture)
)
from db.test_goal_path import _save
from db.test_goal_tracking import _follow, _series
from db.test_household_goal import _goal
from db.test_plan_inputs import _projected
from db.test_services_health import _book
from db.test_services_health_snapshots import NOW, TODAY

from hausbuch.rules.budget import fixed_budget as FB
from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.household_play import PlayDraft, PlaySave
from hausbuch.schemas.plan import FixedBudgetSave, HouseholdScenarioCreate, SpendingChange
from hausbuch.services import fixed_budget as service
from hausbuch.services import household_play, household_scenarios, plan_inputs

pytestmark = pytest.mark.db

EUR = Decimal
DRUGSTORE = ((1, "-20.00", "Drogerie A"), (2, "-30.00", "Drogerie B"), (3, "-40.00", "Drogerie C"))
# Before D671 Lebensmittel was one line for groceries, bakery and drugstore
LEGACY = {C.HH_GROCERIES: EUR("160.00"), C.HH_DINING: EUR("300.00")}


@pytest.fixture
def world(app_engine, fresh_workspaces) -> World:
    """tests/db/test_fixed_budget.py's world with the drugstore."""
    w = World(app_engine, fresh_workspaces[0], now=NOW)
    _, private = _projected(w, groceries=True)
    for month, amount, name in BAKERIES:
        _book(w, private.line(date(2027, month, 12), amount, name=name), amount, C.HH_BAKERY)
    for month, amount, name in DRUGSTORE:
        _book(w, private.line(date(2027, month, 16), amount, name=name), amount, C.HH_DRUGSTORE)
    _series(w)
    _follow(w, None, goal=_goal("100000.00"))
    _legacy_budget(w)
    return w


def _legacy_budget(w: World) -> None:
    """The budget as a save before D671 wrote it: a Lebensmittel line, no Drogerie line. Today's
    saved_from would add the Drogerie line beside it (no budget is stored yet, so it is no
    legacy one), so the line is taken out again, as the stored row of a save before D671 reads."""
    plan_inputs.clear()
    row = w.query(household_scenarios.default_scenario)

    def write(ctx):
        inputs = plan_inputs.PlanInputs(ctx.conn, TODAY)
        r = service.budget_reads(ctx.conn, TODAY, row, inputs, goal=False)
        written = service.saved_from(r, LEGACY, "2027-04")
        amounts = {k: v for k, v in written.amounts.items() if k is not C.HH_DRUGSTORE}
        budget = written.model_copy(update={"amounts": amounts})
        budget = budget.model_copy(update={"saving_at_save": r.income - budget.total})
        data = HouseholdScenarioCreate(
            name=row.name,
            is_default=True,
            supersedes_id=row.id,
            levers=row.levers.model_copy(update={"budget": budget}),
        )
        return household_scenarios.create_scenario(ctx, data, budget=True)

    saved = w.cmd(write).levers.budget
    assert C.HH_GROCERIES in saved.amounts and C.HH_DRUGSTORE not in saved.amounts
    plan_inputs.clear()


def _read(w: World):
    return w.query(service.fixed_budget, TODAY, None, None)


def _reads(w: World):
    row = w.query(household_scenarios.default_scenario)
    return w.query(
        lambda conn: service.budget_reads(
            conn, TODAY, row, plan_inputs.PlanInputs(conn, TODAY), goal=False
        )
    )


def _unlined(w: World) -> dict[C, Decimal]:
    """The categories the plan counts at their usual month beside the saved budget
    (services.plan's planned_spending, services.fixed_budget.counted)."""
    r = _reads(w)
    return FB.unlined(r.levers.budget, r.means, r.levers.budget_class_overrides, r.codes)


def _play_start(view) -> dict[C, Decimal]:
    """frontend/src/components/householdPlayDraft.tsx `playStart`, as
    tests/db/test_fixed_budget_legacy.py builds it."""
    saved = view.saved
    amounts = {
        c.key: saved.amounts.get(c.key, c.usual)
        for c in view.proposal.categories
        if c.key not in saved.covered
    }
    for key, value in saved.amounts.items():
        amounts.setdefault(key, value)
    return amounts


def _draft(w: World, amounts) -> dict:
    row = w.query(household_scenarios.default_scenario)
    return {
        "amounts": amounts,
        "income_changes": row.levers.income_changes,
        "one_offs": row.levers.one_offs,
    }


def test_the_proposal_has_a_drugstore_line_of_its_own(world):
    view = _read(world)
    by_key = {c.key: c for c in view.proposal.categories}
    assert by_key[C.HH_DRUGSTORE].usual == EUR("30.00")
    assert by_key[C.HH_DRUGSTORE].group.value == "drugstore"
    # Lebensmittel: the bakery's 20, 40 and 30 € (the market's 100 € a month is a fixed payment)
    assert by_key[C.HH_GROCERIES].usual == EUR("30.00")


def test_the_legacy_line_stands_for_the_drugstore_and_counts_it_once(world):
    view = _read(world)
    assert view.saved.covered == [C.HH_DRUGSTORE]
    assert _unlined(world) == {}  # never a second time at its usual month
    r = _reads(world)
    assert service.counted(r, r.levers.budget) == r.levers.budget
    judged = {j.key: j for j in view.judgement or []}
    assert C.HH_DRUGSTORE not in judged  # on the Lebensmittel line


def test_durchspielen_keeps_the_legacy_line(world):
    view = _read(world)
    before = view.saved
    amounts = _play_start(view)
    assert C.HH_DRUGSTORE not in amounts
    amounts[C.HH_GROCERIES] = EUR("150.00")  # one amount moved
    got = world.query(household_play.preview, TODAY, PlayDraft(**_draft(world, amounts)))
    assert got.budget.total == got.budget_before.total - EUR("10.00")
    assert [(c.key, c.difference) for c in got.changes] == [(C.HH_GROCERIES, EUR("-10.00"))]
    row = world.cmd(household_play.save, PlaySave(**_draft(world, amounts)))
    saved = row.levers.budget
    assert C.HH_DRUGSTORE not in saved.amounts
    assert saved.total == before.total - EUR("10.00")


def test_budget_pruefen_moves_the_budget_to_todays_keys(world):
    view = _read(world)
    proposal = {c.key: c.amount for c in view.proposal.categories}
    assert C.HH_DRUGSTORE in proposal
    row = world.cmd(service.save_budget, FixedBudgetSave(amounts=proposal))
    assert row.levers.budget.amounts[C.HH_DRUGSTORE] == proposal[C.HH_DRUGSTORE]
    plan_inputs.clear()
    assert _read(world).saved.covered == []
    assert _unlined(world) == {}


def test_a_budget_on_todays_keys_is_never_read_as_a_legacy_one(world):
    """Once the budget holds the Drogerie line, a draft that leaves it out is filled at its
    usual month (as any category with spending, review 3 Dec 2026), not read as a legacy
    Lebensmittel line."""
    view = _read(world)
    world.cmd(
        service.save_budget,
        FixedBudgetSave(amounts={c.key: c.amount for c in view.proposal.categories}),
    )
    plan_inputs.clear()
    view = _read(world)
    amounts = {k: v for k, v in _play_start(view).items() if k is not C.HH_DRUGSTORE}
    row = world.cmd(household_play.save, PlaySave(**_draft(world, amounts)))
    assert row.levers.budget.amounts[C.HH_DRUGSTORE] == EUR("30.00")


def test_als_budget_uebernehmen_folds_a_drugstore_change_onto_the_legacy_line(world):
    """A lasting drugstore change of 20 € lands on the legacy Lebensmittel line, which becomes
    the change's implied month (the drugstore's 20 + the bakery's variable 30 + the market's
    fixed 100 € the budget keeps = 150) less that kept payment: 50. No Drogerie line is added
    and no other line moves."""
    before = _read(world).saved
    drugstore = SpendingChange(code=C.HH_DRUGSTORE, monthly=EUR("20.00"), from_month="2027-04")
    _save(world, spending_changes=[drugstore])
    row = world.cmd(service.adopt_changes)
    budget = row.levers.budget
    assert budget.amounts == {**before.amounts, C.HH_GROCERIES: EUR("50.00")}
    assert row.levers.spending_changes == []


def test_a_body_with_a_drogerie_line_moves_the_budget_to_todays_keys(world):
    """A body with a Drogerie line beside the Lebensmittel line (what „Budget prüfen“ sends:
    the proposal holds both) is a budget on today's keys: its Lebensmittel line no longer
    stands for the drugstore. The screens send it only as the proposal whole (fixedBudget.tsx)
    or, in Durchspielen, without the categories `saved.covered` lists (householdPlayDraft.tsx),
    so the old Lebensmittel amount never stands beside a Drogerie line from a screen."""
    amounts = {**LEGACY, C.HH_GROCERIES: EUR("30.00"), C.HH_DRUGSTORE: EUR("30.00")}
    row = world.cmd(service.save_budget, FixedBudgetSave(amounts=amounts))
    assert row.levers.budget.amounts[C.HH_DRUGSTORE] == EUR("30.00")
    plan_inputs.clear()
    assert _read(world).saved.covered == []
